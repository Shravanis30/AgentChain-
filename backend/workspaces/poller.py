import asyncio
import logging
from datetime import datetime, timezone, timedelta
from sqlalchemy import select, func

from backend.db.session import async_session_factory
from backend.db.models import ExecutionJob, WorkspaceContainer, WorkspaceLease, WorkflowNode, utc_now
from backend.workspaces.lifecycle import lifecycle_manager


async def refresh_workspace_telemetry(session, workspaces: list[WorkspaceContainer]) -> None:
    """Updates live CPU usage and uptime on WorkspaceContainer rows from Docker stats or runtime load."""
    if not workspaces:
        return
    agent_ids = {w.agent_id for w in workspaces if w.agent_id and w.status == "RUNNING"}
    active_by_agent: dict[str, int] = {}
    if agent_ids:
        rows = (
            await session.execute(
                select(WorkflowNode.agent_id, func.count(ExecutionJob.id))
                .join(ExecutionJob, ExecutionJob.node_id == WorkflowNode.id)
                .where(WorkflowNode.agent_id.in_(agent_ids), ExecutionJob.status.in_(["QUEUED", "RUNNING"]))
                .group_by(WorkflowNode.agent_id)
            )
        ).all()
        active_by_agent = {ag_id: int(cnt) for ag_id, cnt in rows if ag_id}

    now = utc_now()
    for ws in workspaces:
        if ws.status != "RUNNING":
            ws.cpu_usage_percent = 0.0
            continue
        created_at = ws.created_at if getattr(ws.created_at, "tzinfo", None) else ws.created_at.replace(tzinfo=timezone.utc)
        ws.uptime_seconds = max(1, int((now - created_at).total_seconds()))
        active_jobs = active_by_agent.get(ws.agent_id, 0)
        cid = ws.docker_container_id or ""
        if not cid or cid.startswith("cloud-"):
            ws.cpu_usage_percent = lifecycle_manager.sample_host_cpu_percent(active_jobs)
        else:
            info = lifecycle_manager.inspect_container(cid)
            docker_cpu = float(info.get("cpu_usage_percent") or 0.0)
            ws.cpu_usage_percent = docker_cpu if docker_cpu > 0.0 else lifecycle_manager.sample_host_cpu_percent(active_jobs)
            if info.get("ram_usage_mb"):
                ws.ram_usage_mb = int(info["ram_usage_mb"])

logger = logging.getLogger("agentchain.workspaces.poller")

class WorkspacePoller:
    """Background worker reconciling container states and enforcing lease duration auto-stops."""

    def __init__(self, interval_seconds: int = 30):
        self.interval_seconds = interval_seconds
        self.is_running = False
        self._task: asyncio.Task = None

    async def start(self):
        """Starts the background polling loop."""
        if self.is_running:
            return
        self.is_running = True
        logger.info(f"[WorkspacePoller] Starting background poller loop (every {self.interval_seconds}s)")
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self):
        """Stops the background poller loop."""
        self.is_running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("[WorkspacePoller] Background poller loop stopped.")

    async def _run_loop(self):
        while self.is_running:
            try:
                await self.poll_workspaces()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[WorkspacePoller] Error during poll iteration: {e}")

            try:
                await asyncio.sleep(self.interval_seconds)
            except asyncio.CancelledError:
                break

    async def poll_workspaces(self):
        """Check all 'RUNNING' workspaces against real Docker status and paid lease durations."""
        async with async_session_factory() as session:
            stmt = select(WorkspaceContainer).where(WorkspaceContainer.status == "RUNNING")
            res = await session.execute(stmt)
            workspaces = res.scalars().all()

            if not workspaces:
                return

            now = utc_now()

            for ws in workspaces:
                container_id = ws.docker_container_id
                if not container_id:
                    continue

                # 1. Query real Docker status (skip for cloud serverless runtimes)
                if container_id.startswith("cloud-"):
                    real_status = "RUNNING"
                else:
                    inspection = lifecycle_manager.inspect_container(container_id)
                    real_status = inspection.get("status", "STOPPED")

                # If container exited or died outside of app control
                if real_status != "RUNNING":
                    logger.info(
                        f"[WorkspacePoller] Workspace {ws.id} container {container_id[:12]} "
                        f"no longer running (real status: {real_status}). Updating DB."
                    )
                    ws.status = real_status
                    await session.commit()
                    continue

                # 2. Check duration limits and auto-stop if expired
                has_expired = False
                reason = ""

                # Check fixed duration days (CUSTOM_FLAT)
                c_at = ws.created_at if getattr(ws.created_at, "tzinfo", None) else ws.created_at.replace(tzinfo=timezone.utc)
                if ws.pricing_mode == "CUSTOM_FLAT" and ws.flat_duration_days:
                    expiry = c_at + timedelta(days=ws.flat_duration_days)
                    if now >= expiry:
                        has_expired = True
                        reason = f"Fixed flat duration of {ws.flat_duration_days} days reached"

                # Check active leases
                lease_stmt = (
                    select(WorkspaceLease)
                    .where(WorkspaceLease.workspace_id == ws.id)
                    .order_by(WorkspaceLease.created_at.desc())
                )
                lease_res = await session.execute(lease_stmt)
                latest_lease = lease_res.scalars().first()

                if latest_lease and latest_lease.status == "ACTIVE":
                    lease_c_at = latest_lease.created_at if getattr(latest_lease.created_at, "tzinfo", None) else latest_lease.created_at.replace(tzinfo=timezone.utc)
                    lease_expiry = lease_c_at + timedelta(hours=latest_lease.duration_hours)
                    if now >= lease_expiry:
                        latest_lease.status = "COMPLETED"
                        has_expired = True
                        reason = f"Lease period ({latest_lease.duration_hours}h) completed"

                if has_expired:
                    logger.info(
                        f"[WorkspacePoller] Auto-stopping expired workspace {ws.id} "
                        f"({container_id[:12]}): {reason}"
                    )
                    lifecycle_manager.stop_container(container_id, remove=True)
                    ws.status = "STOPPED"
                    ws.cpu_usage_percent = 0.0
                    await session.commit()

            await refresh_workspace_telemetry(session, workspaces)
            await session.commit()

workspace_poller = WorkspacePoller(interval_seconds=30)

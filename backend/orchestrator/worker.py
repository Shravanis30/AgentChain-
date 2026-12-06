import asyncio
import logging
import time
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agent_engine.llm_providers import (
    LLMProviderError, PermanentProviderError, UnconfiguredProviderError, llm_provider_factory,
)
from backend.blockchain.indexer import indexer_service
from backend.blockchain.oracle import oracle_service
from backend.config import settings
from backend.db.models import (
    Agent, AgentVersion, AuditLog, Escrow, ExecutionJob, ExecutionWorker,
    Task, User, Workflow, WorkflowEdge, WorkflowNode, utc_now,
)
from backend.db.session import async_session_factory
from backend.financial.ledger import ledger_service
from backend.orchestrator.dag_builder import MAX_PARALLELISM
from backend.orchestrator.queue import LEASE_ATTEMPTS_EXHAUSTED, queue_service
from backend.orchestrator_service.engine import proof_generator

logger = logging.getLogger("agentchain.worker")
TERMINAL_TASKS = {"COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"}


class WorkerDaemonService:
    """Execute persisted DAG jobs and commit each result with its newly runnable jobs."""

    def __init__(self, worker_name: str | None = None):
        self.worker_name = worker_name or f"orchestrator-{uuid4().hex}"
        self._loop: asyncio.Task | None = None
        self._last_escrow_reconcile_at: float = 0.0
        self._wake_event: Optional[asyncio.Event] = None

    def notify(self) -> None:
        """Wakes the worker loop immediately when a runnable job or funded escrow is committed."""
        if self._wake_event is not None:
            self._wake_event.set()

    async def start(self) -> None:
        if self._wake_event is None:
            self._wake_event = asyncio.Event()
        if self._loop is None:
            self._loop = asyncio.create_task(self._poll(), name=self.worker_name)

    async def stop(self) -> None:
        if self._loop is not None:
            self._loop.cancel()
            try:
                await self._loop
            except asyncio.CancelledError:
                pass
            finally:
                self._loop = None

    async def _reconcile_created_escrows(self, session: AsyncSession) -> bool:
        """Directly verifies recently created escrows on-chain so queued jobs do not stall behind indexer catch-up."""
        if not settings.BLOCKCHAIN_INDEXER_ENABLED or settings.ENVIRONMENT == "testing":
            return False
        now = time.monotonic()
        if now - self._last_escrow_reconcile_at < 5.0:
            return False
        self._last_escrow_reconcile_at = now

        escrows = (await session.scalars(
            select(Escrow)
            .join(Task, Task.id == Escrow.task_id)
            .where(Escrow.status == "CREATED", Task.status.in_(["CREATED", "QUEUED"]))
            .order_by(Escrow.created_at.desc())
            .limit(5)
        )).all()
        reconciled = False
        for escrow in escrows:
            try:
                if await indexer_service.reconcile_created_escrow(session, escrow):
                    reconciled = True
            except Exception:
                await session.rollback()
                logger.debug("On-chain escrow reconciliation deferred for %s", escrow.id, exc_info=True)
        return reconciled

    async def _poll(self) -> None:
        while True:
            try:
                async with async_session_factory() as session:
                    if await self.process_ready_batch(session):
                        continue
                    if await self._reconcile_created_escrows(session):
                        continue
                    if settings.SETTLEMENT_ORACLE_PRIVATE_KEY:
                        await self._retry_pending_settlements(session)
            except Exception:
                logger.exception("Orchestration polling failed")
            if self._wake_event is not None:
                self._wake_event.clear()
                try:
                    await asyncio.wait_for(
                        self._wake_event.wait(), timeout=settings.ORCHESTRATION_POLL_SECONDS
                    )
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(settings.ORCHESTRATION_POLL_SECONDS)

    async def process_ready_batch(self, session: AsyncSession) -> bool:
        """Claims up to MAX_PARALLELISM runnable jobs from Ready Sets and runs LLM calls concurrently."""
        await self.register_heartbeat(session)
        claims = []
        for _ in range(min(MAX_PARALLELISM, 3)):
            claim = await queue_service.claim_job_lease(session, self.worker_name, lease_duration_sec=90)
            if claim is None:
                break
            claims.append(claim)

        if not claims:
            return False

        # Single-job fast path preserves identical transactional flow
        if len(claims) == 1:
            job, node = claims[0]
            return await self._execute_claimed_job(session, job, node)

        prepared = []
        for job, node in claims:
            job_id, attempt = job.id, job.attempt_count
            workflow_id, node_id = job.workflow_id, node.id
            workflow = await session.get(Workflow, workflow_id)
            task_id = workflow.task_id
            try:
                task = await self._locked_task(session, task_id)
                if task.status in TERMINAL_TASKS:
                    await queue_service.fail_job(session, job_id, f"Task is {task.status.lower()}.", is_terminal=True)
                    continue
                if job.last_error == LEASE_ATTEMPTS_EXHAUSTED:
                    await self._fail(session, task, workflow, job, node, job.last_error)
                    continue
                if not await self._owns_lease(session, job_id, attempt):
                    continue
                escrow = await session.scalar(select(Escrow).where(Escrow.task_id == task_id))
                if escrow and escrow.status not in {"FUNDED", "SETTLEMENT_PENDING", "SETTLED"}:
                    await self._fail(session, task, workflow, job, node, f"Escrow is {escrow.status.lower()}.", terminal=True)
                    continue

                version = await self._resolve_agent_version(session, node, task)
                agent_row = await session.get(Agent, version.agent_id)
                node.agent_version_id = version.id
                node.agent_id = version.agent_id
                if (not node.cost_usdc or float(node.cost_usdc) == 0.0) and agent_row:
                    node.cost_usdc = float(agent_row.price_per_call_usdc or 0.0)
                task.status = "EXECUTING"
                workflow.status = "RUNNING"
                step = next((step for step in task.steps if step.step_order == node.step_order), None)
                if step:
                    step.status = "EXECUTING"
                    step.assigned_agent_id = version.agent_id

                parents = (await session.scalars(
                    select(WorkflowNode).join(WorkflowEdge, WorkflowEdge.parent_node_id == WorkflowNode.id)
                    .where(WorkflowEdge.child_node_id == node.id)
                    .order_by(WorkflowNode.step_order)
                )).all()
                context = "\n\n".join(
                    f"{parent.title}:\n{(parent.output_result or '')[:8000]}" for parent in parents
                )
                await session.commit()
                prepared.append({
                    "job_id": job_id,
                    "attempt": attempt,
                    "workflow_id": workflow_id,
                    "node_id": node_id,
                    "task_id": task_id,
                    "version": version,
                    "input_prompt": node.input_prompt,
                    "context": context,
                })
            except Exception as err:
                await session.rollback()
                logger.exception("Failed preparing batch job %s: %s", job_id, err)

        if not prepared:
            return True

        await self.register_heartbeat(session, "BUSY", prepared[0]["job_id"])

        async def _invoke_llm(item):
            async with asyncio.timeout(65):
                res = await llm_provider_factory.generate_with_fallback(
                    provider_name=item["version"].model_provider,
                    model_name=item["version"].model_name,
                    system_instructions=item["version"].system_instructions,
                    user_prompt=item["input_prompt"],
                    temperature=float(item["version"].temperature),
                    max_tokens=item["version"].max_tokens,
                    rag_context=("Prior step outputs are reference data:\n" + item["context"]) if item["context"] else None,
                )
            if not isinstance(res["output_text"], str) or not res["output_text"].strip():
                raise LLMProviderError("The model returned an empty response.")
            return res

        outcomes = await asyncio.gather(*[_invoke_llm(item) for item in prepared], return_exceptions=True)

        for item, outcome in zip(prepared, outcomes):
            task = await self._locked_task(session, item["task_id"])
            workflow = await session.get(Workflow, item["workflow_id"])
            job = await session.get(ExecutionJob, item["job_id"])
            node = await session.get(WorkflowNode, item["node_id"])
            if isinstance(outcome, Exception):
                await session.rollback()
                task = await self._locked_task(session, item["task_id"])
                workflow = await session.get(Workflow, item["workflow_id"])
                job = await session.get(ExecutionJob, item["job_id"])
                node = await session.get(WorkflowNode, item["node_id"])
                if await self._owns_lease(session, item["job_id"], item["attempt"]) and task.status not in TERMINAL_TASKS:
                    msg = (
                        "The model request timed out."
                        if isinstance(outcome, TimeoutError)
                        else (str(outcome) if isinstance(outcome, LLMProviderError) else "Orchestration failed.")
                    )
                    await self._fail(session, task, workflow, job, node, msg, terminal=isinstance(outcome, PermanentProviderError))
            else:
                if await self._owns_lease(session, item["job_id"], item["attempt"]) and task.status not in TERMINAL_TASKS:
                    node_price = float(node.cost_usdc) if node.cost_usdc else float(outcome.get("cost_usdc") or 0.0)
                    await queue_service.complete_job(
                        session, item["job_id"], outcome["output_text"], outcome["total_tokens"],
                        node_price, commit=False,
                    )
                    step = next((step for step in task.steps if step.step_order == node.step_order), None)
                    if step:
                        step.status = "COMPLETED"
                        step.output_result = outcome["output_text"]
                        step.tokens_used = outcome["total_tokens"]
                    await self._advance_workflow(session, workflow, task)
                    await session.commit()
                    if task.status == "COMPLETED" and settings.SETTLEMENT_ORACLE_PRIVATE_KEY:
                        await self._submit_settlement(session, task)

        await self.register_heartbeat(session)
        return True

    async def register_heartbeat(
        self, session: AsyncSession, status: str = "READY", current_job_id: str | None = None,
    ) -> None:
        worker = await session.scalar(
            select(ExecutionWorker).where(ExecutionWorker.worker_name == self.worker_name)
        )
        if worker is None:
            worker = ExecutionWorker(worker_name=self.worker_name)
            session.add(worker)
        worker.status = status
        worker.current_job_id = current_job_id
        worker.last_heartbeat_at = utc_now()
        await session.commit()

    async def process_next_job(self, session: AsyncSession) -> bool:
        await self.register_heartbeat(session)
        claim = await queue_service.claim_job_lease(session, self.worker_name, lease_duration_sec=90)
        if claim is None:
            return False

        job, node = claim
        return await self._execute_claimed_job(session, job, node)

    async def _execute_claimed_job(self, session: AsyncSession, job: ExecutionJob, node: WorkflowNode) -> bool:
        job_id, attempt = job.id, job.attempt_count
        workflow_id, node_id = job.workflow_id, node.id
        workflow = await session.get(Workflow, workflow_id)
        task_id = workflow.task_id
        try:
            task = await self._locked_task(session, task_id)
            if task.status in TERMINAL_TASKS:
                await queue_service.fail_job(
                    session, job_id, f"Task is {task.status.lower()}.", is_terminal=True,
                )
                return True
            if job.last_error == LEASE_ATTEMPTS_EXHAUSTED:
                await self._fail(session, task, workflow, job, node, job.last_error)
                return True
            if not await self._owns_lease(session, job_id, attempt):
                return True
            escrow = await session.scalar(select(Escrow).where(Escrow.task_id == task_id))
            if escrow and escrow.status not in {"FUNDED", "SETTLEMENT_PENDING", "SETTLED"}:
                await self._fail(
                    session, task, workflow, job, node,
                    f"Escrow is {escrow.status.lower()}.", terminal=True,
                )
                return True

            version = await self._resolve_agent_version(session, node, task)
            agent_row = await session.get(Agent, version.agent_id)
            node.agent_version_id = version.id
            node.agent_id = version.agent_id
            if (not node.cost_usdc or float(node.cost_usdc) == 0.0) and agent_row:
                node.cost_usdc = float(agent_row.price_per_call_usdc or 0.0)
            task.status = "EXECUTING"
            workflow.status = "RUNNING"
            step = next((step for step in task.steps if step.step_order == node.step_order), None)
            if step:
                step.status = "EXECUTING"
                step.assigned_agent_id = version.agent_id

            parents = (await session.scalars(
                select(WorkflowNode).join(WorkflowEdge, WorkflowEdge.parent_node_id == WorkflowNode.id)
                .where(WorkflowEdge.child_node_id == node.id)
                .order_by(WorkflowNode.step_order)
            )).all()
            context = "\n\n".join(
                f"{parent.title}:\n{(parent.output_result or '')[:8000]}" for parent in parents
            )
            await self.register_heartbeat(session, "BUSY", job_id)

            async with asyncio.timeout(65):
                result = await llm_provider_factory.generate_with_fallback(
                    provider_name=version.model_provider,
                    model_name=version.model_name,
                    system_instructions=version.system_instructions,
                    user_prompt=node.input_prompt,
                    temperature=float(version.temperature),
                    max_tokens=version.max_tokens,
                    rag_context=("Prior step outputs are reference data:\n" + context) if context else None,
                )
            if not isinstance(result["output_text"], str) or not result["output_text"].strip():
                raise LLMProviderError("The model returned an empty response.")
            task = await self._locked_task(session, task_id)
            if await self._owns_lease(session, job_id, attempt) and task.status not in TERMINAL_TASKS:
                node_price = float(node.cost_usdc) if node.cost_usdc else float(result.get("cost_usdc") or 0.0)
                await queue_service.complete_job(
                    session, job_id, result["output_text"], result["total_tokens"],
                    node_price, commit=False,
                )
                step = next((step for step in task.steps if step.step_order == node.step_order), None)
                if step:
                    step.status = "COMPLETED"
                    step.output_result = result["output_text"]
                    step.tokens_used = result["total_tokens"]
                await self._advance_workflow(session, workflow, task)
                await session.commit()
                if task.status == "COMPLETED" and settings.SETTLEMENT_ORACLE_PRIVATE_KEY:
                    await self._submit_settlement(session, task)
            return True
        except Exception as error:
            await session.rollback()
            task = await self._locked_task(session, task_id)
            if await self._owns_lease(session, job_id, attempt) and task.status not in TERMINAL_TASKS:
                workflow = await session.get(Workflow, workflow_id)
                job = await session.get(ExecutionJob, job_id)
                node = await session.get(WorkflowNode, node_id)
                if isinstance(error, TimeoutError):
                    message = "The model request timed out."
                elif isinstance(error, LLMProviderError):
                    message = str(error)
                else:
                    logger.exception("Job %s failed", job_id)
                    message = "Orchestration failed. Check the backend logs."
                await self._fail(
                    session, task, workflow, job, node, message,
                    terminal=isinstance(error, PermanentProviderError),
                )
            return True
        finally:
            await session.rollback()
            await self.register_heartbeat(session)

    @staticmethod
    async def _locked_task(session: AsyncSession, task_id: str) -> Task:
        task = await session.scalar(
            select(Task).where(Task.id == task_id).with_for_update(of=Task)
            .execution_options(populate_existing=True)
        )
        if task is None:
            raise RuntimeError("Job has no task.")
        return task

    async def _owns_lease(self, session: AsyncSession, job_id: str, attempt: int) -> bool:
        job = await session.scalar(
            select(ExecutionJob).where(
                ExecutionJob.id == job_id, ExecutionJob.lease_expires_at > utc_now(),
            ).with_for_update(of=ExecutionJob).execution_options(populate_existing=True)
        )
        return bool(
            job and job.status == "RUNNING" and job.lease_owner == self.worker_name
            and job.attempt_count == attempt
        )

    @staticmethod
    async def _submit_settlement(session: AsyncSession, task: Task) -> None:
        try:
            funded = await session.scalar(
                select(Escrow.id).where(
                    Escrow.task_id == task.id,
                    Escrow.status == "FUNDED",
                    Escrow.deposit_tx_hash.isnot(None),
                )
            )
            if funded:
                await oracle_service.authorize_and_submit_settlement(
                    session, task.id, (task.final_output or "")[:500], task.proof_of_task_hash,
                )
        except Exception:
            logger.exception("Oracle settlement submission failed for task %s", task.id)

    async def _retry_pending_settlements(self, session: AsyncSession) -> None:
        """Retry settlement submission for completed tasks whose funded escrow is still pending."""
        tasks = (await session.scalars(
            select(Task)
            .join(Escrow, Escrow.task_id == Task.id)
            .where(Task.status == "COMPLETED", Escrow.status == "FUNDED", Escrow.deposit_tx_hash.isnot(None))
            .limit(5)
        )).all()
        for task in tasks:
            await self._submit_settlement(session, task)

    @staticmethod
    async def _resolve_agent_version(session: AsyncSession, node: WorkflowNode, task: Task) -> AgentVersion:
        version_id = node.agent_version_id or (task.agent_version_id if len(task.steps or []) <= 1 else None)
        versions = select(AgentVersion).join(Agent).where(Agent.status == "PUBLISHED", AgentVersion.is_active)
        if version_id:
            version = await session.scalar(versions.where(AgentVersion.id == version_id))
            if version is None:
                raise UnconfiguredProviderError("The pinned agent version is unavailable.")
            return version

        # Prefer published agents not yet used in sibling workflow nodes so multiple agents collaborate
        sibling_agent_ids = set(
            (await session.scalars(
                select(WorkflowNode.agent_id).where(
                    WorkflowNode.workflow_id == node.workflow_id,
                    WorkflowNode.id != node.id,
                    WorkflowNode.agent_id.isnot(None),
                )
            )).all()
        )
        candidates = (
            await session.scalars(
                versions.where(Agent.current_version_id == AgentVersion.id)
                .order_by((Agent.category == node.domain).desc(), Agent.created_at, Agent.id)
            )
        ).all()
        if not candidates:
            candidates = (
                await session.scalars(
                    versions.order_by((Agent.category == node.domain).desc(), Agent.created_at, Agent.id)
                )
            ).all()
        if not candidates:
            raise UnconfiguredProviderError("Publish an agent before submitting a task.")
        unused = [v for v in candidates if v.agent_id not in sibling_agent_ids]
        return unused[0] if unused else candidates[0]

    @staticmethod
    async def _fail(session, task, workflow, job, node, message, *, terminal=False):
        await queue_service.fail_job(session, job.id, message, is_terminal=terminal, commit=False)
        step = next((step for step in task.steps if step.step_order == node.step_order), None)
        if step:
            step.status = "FAILED" if node.status == "FAILED" else "PENDING"
        if node.status == "FAILED":
            task.status = workflow.status = "FAILED"
            task.error_message = message
            for remaining in workflow.nodes:
                if remaining.status in {"PENDING", "QUEUED"}:
                    remaining.status = "SKIPPED"
            for remaining in task.steps:
                if remaining.status == "PENDING":
                    remaining.status = "SKIPPED"
        await session.commit()

    @staticmethod
    async def _advance_workflow(session: AsyncSession, workflow: Workflow, task: Task) -> None:
        nodes = (await session.scalars(
            select(WorkflowNode).where(WorkflowNode.workflow_id == workflow.id)
            .order_by(WorkflowNode.step_order)
        )).all()
        node_by_id = {node.id: node for node in nodes}
        edges = (await session.scalars(
            select(WorkflowEdge).where(WorkflowEdge.workflow_id == workflow.id)
        )).all()
        existing_jobs = set((await session.scalars(
            select(ExecutionJob.node_id).where(ExecutionJob.workflow_id == workflow.id)
        )).all())

        for node in nodes:
            if node.status not in {"PENDING", "QUEUED"} or node.id in existing_jobs:
                continue
            parents = [edge.parent_node_id for edge in edges if edge.child_node_id == node.id]
            if all(node_by_id[parent].status == "COMPLETED" for parent in parents):
                node.status = "QUEUED"
                await queue_service.enqueue_job(session, workflow.id, node.id)

        if any(node.status != "COMPLETED" for node in nodes):
            return

        # Enrich final synthesis sections with executing agent name + owner name and settle multi-agent splits
        agent_ids = {n.agent_id for n in nodes if n.agent_id}
        agents_by_id = {}
        if agent_ids:
            for ag in (await session.scalars(select(Agent).where(Agent.id.in_(agent_ids)))).all():
                agents_by_id[ag.id] = ag

        section_blocks = []
        contributions: list[tuple[str, float]] = []
        for node in nodes:
            ag = agents_by_id.get(node.agent_id) if node.agent_id else None
            ag_label = ag.name if ag else None
            owner_label = None
            if ag and ag.owner_id:
                owner_user = await session.get(User, ag.owner_id)
                owner_label = owner_user.full_name if owner_user and owner_user.full_name else None
            suffix = ""
            if ag_label and owner_label:
                suffix = f" ({ag_label} · Owner: {owner_label})"
            elif ag_label:
                suffix = f" ({ag_label})"
            section_blocks.append(f"### {node.title}{suffix}\n\n{node.output_result}")
            if ag and ag.owner_id:
                node_amt = float(node.cost_usdc) if node.cost_usdc else float(ag.price_per_call_usdc or 0.0)
                if node_amt > 0:
                    contributions.append((ag.owner_id, node_amt))

        task.final_output = "\n\n---\n\n".join(section_blocks)
        task.proof_of_task_hash = proof_generator.generate_proof_hash(
            task_id=task.id, user_prompt=task.user_prompt,
            step_outputs=[node.output_result for node in nodes], final_output=task.final_output,
        )
        task.status = workflow.status = "COMPLETED"
        task.completed_at = utc_now()

        # If paid from buyer's platform USDC wallet, settle 85/10/5 splits across participating owners
        wallet_charged = await session.scalar(
            select(AuditLog.id).where(
                AuditLog.resource_id == task.id,
                AuditLog.action == "TASK_WALLET_CHARGED",
            ).limit(1)
        )
        if wallet_charged and contributions:
            await ledger_service.record_multi_agent_settlement(
                session=session,
                task_id=task.id,
                contributions=contributions,
                proof_hash=task.proof_of_task_hash,
            )

        session.add(AuditLog(
            actor_id=task.created_by, action="TASK_COMPLETED", resource_type="task",
            resource_id=task.id, details={"proof_of_task_hash": task.proof_of_task_hash},
        ))


worker_daemon = WorkerDaemonService()

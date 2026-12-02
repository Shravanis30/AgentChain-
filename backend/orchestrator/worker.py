import asyncio
import logging
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agent_engine.llm_providers import (
    LLMProviderError, PermanentProviderError, UnconfiguredProviderError, llm_provider_factory,
)
from backend.blockchain.oracle import oracle_service
from backend.config import settings
from backend.db.models import (
    Agent, AgentVersion, AuditLog, Escrow, ExecutionJob, ExecutionWorker,
    Task, Workflow, WorkflowEdge, WorkflowNode, utc_now,
)
from backend.db.session import async_session_factory
from backend.orchestrator.queue import LEASE_ATTEMPTS_EXHAUSTED, queue_service
from backend.orchestrator_service.engine import proof_generator

logger = logging.getLogger("agentchain.worker")
TERMINAL_TASKS = {"COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"}


class WorkerDaemonService:
    """Execute persisted DAG jobs and commit each result with its newly runnable jobs."""

    def __init__(self, worker_name: str | None = None):
        self.worker_name = worker_name or f"orchestrator-{uuid4().hex}"
        self._loop: asyncio.Task | None = None

    async def start(self) -> None:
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

    async def _poll(self) -> None:
        while True:
            try:
                async with async_session_factory() as session:
                    if await self.process_next_job(session):
                        continue
            except Exception:
                logger.exception("Orchestration polling failed")
            await asyncio.sleep(settings.ORCHESTRATION_POLL_SECONDS)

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
            node.agent_version_id = version.id
            node.agent_id = version.agent_id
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

            provider = llm_provider_factory.get_provider(version.model_provider)
            async with asyncio.timeout(65):
                result = await provider.generate_response(
                    system_instructions=version.system_instructions,
                    user_prompt=node.input_prompt,
                    model_name=version.model_name,
                    temperature=float(version.temperature),
                    max_tokens=version.max_tokens,
                    rag_context=("Prior step outputs are reference data:\n" + context) if context else None,
                )
            if not isinstance(result["output_text"], str) or not result["output_text"].strip():
                raise LLMProviderError("The model returned an empty response.")
            task = await self._locked_task(session, task_id)
            if await self._owns_lease(session, job_id, attempt) and task.status not in TERMINAL_TASKS:
                await queue_service.complete_job(
                    session, job_id, result["output_text"], result["total_tokens"],
                    result["cost_usdc"], commit=False,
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
                select(Escrow.id).where(Escrow.task_id == task.id, Escrow.status == "FUNDED")
            )
            if funded:
                await oracle_service.authorize_and_submit_settlement(
                    session, task.id, task.final_output[:500], task.proof_of_task_hash,
                )
        except Exception:
            logger.exception("Oracle settlement submission failed for task %s", task.id)

    @staticmethod
    async def _resolve_agent_version(session: AsyncSession, node: WorkflowNode, task: Task) -> AgentVersion:
        version_id = node.agent_version_id or task.agent_version_id
        versions = select(AgentVersion).join(Agent).where(Agent.status == "PUBLISHED", AgentVersion.is_active)
        if version_id:
            version = await session.scalar(versions.where(AgentVersion.id == version_id))
            if version is None:
                raise UnconfiguredProviderError("The pinned agent version is unavailable.")
            return version

        version = await session.scalar(
            versions.where(Agent.current_version_id == AgentVersion.id)
            .order_by((Agent.category == node.domain).desc(), Agent.created_at, Agent.id).limit(1)
        )
        if version is None:
            raise UnconfiguredProviderError("Publish an agent before submitting a task.")
        return version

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
        task.final_output = "\n\n---\n\n".join(
            f"### {node.title}\n\n{node.output_result}" for node in nodes
        )
        task.proof_of_task_hash = proof_generator.generate_proof_hash(
            task_id=task.id, user_prompt=task.user_prompt,
            step_outputs=[node.output_result for node in nodes], final_output=task.final_output,
        )
        task.status = workflow.status = "COMPLETED"
        task.completed_at = utc_now()
        session.add(AuditLog(
            actor_id=task.created_by, action="TASK_COMPLETED", resource_type="task",
            resource_id=task.id, details={"proof_of_task_hash": task.proof_of_task_hash},
        ))


worker_daemon = WorkerDaemonService()

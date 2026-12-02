import pytest
import pytest_asyncio
from datetime import timedelta
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import select

from backend.db.models import Base, User, Task, Workflow, WorkflowNode, ExecutionJob, ExecutionWorker, utc_now
from backend.db.bootstrap import bootstrap_roles_and_permissions
from backend.orchestrator.queue import queue_service
from backend.orchestrator.worker import worker_daemon

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

@pytest_asyncio.fixture
async def session():
    engine = create_async_engine(TEST_DATABASE_URL, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as s:
        await bootstrap_roles_and_permissions(s)
        yield s

    await engine.dispose()

@pytest.mark.asyncio
async def test_worker_registration_and_heartbeat(session: AsyncSession):
    await worker_daemon.register_heartbeat(session, status="READY")

    stmt = select(ExecutionWorker).where(ExecutionWorker.worker_name == worker_daemon.worker_name)
    res = await session.execute(stmt)
    worker = res.scalar_one_or_none()

    assert worker is not None
    assert worker.status == "READY"

@pytest.mark.asyncio
async def test_atomic_job_leasing_and_lease_expiration_recovery(session: AsyncSession):
    user = User(full_name="Client")
    session.add(user)
    await session.flush()

    task = Task(created_by=user.id, title="Lease Task", user_prompt="Prompt", status="QUEUED")
    session.add(task)
    await session.flush()

    wf = Workflow(task_id=task.id, created_by=user.id, status="CREATED")
    session.add(wf)
    await session.flush()

    node = WorkflowNode(workflow_id=wf.id, step_order=1, domain="coding", title="Code Node", input_prompt="Prompt", status="QUEUED")
    session.add(node)
    await session.flush()

    job = await queue_service.enqueue_job(session=session, workflow_id=wf.id, node_id=node.id)

    # Claim job lease by Worker 1
    claim1 = await queue_service.claim_job_lease(session=session, worker_name="worker-1", lease_duration_sec=30)
    assert claim1 is not None
    leased_job, leased_node = claim1
    assert leased_job.lease_owner == "worker-1"
    assert leased_job.status == "RUNNING"

    # Worker 2 attempting to claim same job while lease is valid MUST receive None
    claim2 = await queue_service.claim_job_lease(session=session, worker_name="worker-2", lease_duration_sec=30)
    assert claim2 is None

    # Simulate Worker 1 crash and lease expiration
    leased_job.lease_expires_at = utc_now() - timedelta(seconds=10)
    await session.commit()

    # Worker 2 can now claim expired lease job!
    claim3 = await queue_service.claim_job_lease(session=session, worker_name="worker-2", lease_duration_sec=30)
    assert claim3 is not None
    reclaimed_job, _ = claim3
    assert reclaimed_job.lease_owner == "worker-2"
    assert reclaimed_job.attempt_count == 2


@pytest.mark.asyncio
async def test_submitted_dag_passes_results_to_dependents_and_completes(session, monkeypatch):
    from backend.agent_engine.llm_providers import llm_provider_factory
    from backend.db.models import Agent, AgentVersion
    from backend.routers.tasks import SubmitTaskSchema, submit_multi_agent_task

    user = User(full_name="Workflow owner")
    session.add(user)
    await session.flush()
    agent = Agent(owner_id=user.id, name="Documentation", slug="documentation",
                  description="Documentation workflows", category="general", status="PUBLISHED")
    session.add(agent)
    await session.flush()
    version = AgentVersion(agent_id=agent.id, version="v1.0.0", system_instructions="Write documentation.")
    session.add(version)
    await session.flush()
    agent.current_version_id = version.id
    requests = []

    class Provider:
        async def generate_response(self, **arguments):
            requests.append(arguments)
            return {"output_text": f"Document output {len(requests)}", "total_tokens": 7, "cost_usdc": 0}

    monkeypatch.setattr(llm_provider_factory, "get_provider", lambda _: Provider())
    response = await submit_multi_agent_task(
        req=SubmitTaskSchema(title="Write a guide", user_prompt="Write a setup guide for new developers."),
        user=user, session=session,
    )
    assert response["current_status"] == "QUEUED"
    assert not requests
    for _ in range(3):
        assert await worker_daemon.process_next_job(session)
    assert not await worker_daemon.process_next_job(session)

    task = await session.get(Task, response["task_id"], populate_existing=True)
    assert task.status == "COMPLETED"
    assert task.proof_of_task_hash.startswith("0x")
    assert [step.status for step in task.steps] == ["COMPLETED"] * 3
    assert [step.output_result for step in task.steps] == [f"Document output {i}" for i in range(1, 4)]
    assert requests[0]["rag_context"] is None
    assert "Document output 1" in requests[1]["rag_context"]
    assert "Document output 2" in requests[2]["rag_context"]
    assert "Document output 3" in task.final_output


@pytest.mark.asyncio
async def test_failed_workflow_exposes_reason_and_skips_unrun_steps(session):
    from backend.routers.tasks import SubmitTaskSchema, submit_multi_agent_task

    user = User(full_name="Workflow owner")
    session.add(user)
    await session.flush()
    response = await submit_multi_agent_task(
        req=SubmitTaskSchema(title="Write a guide", user_prompt="Write a setup guide for new developers."),
        user=user, session=session,
    )
    assert await worker_daemon.process_next_job(session)
    assert not await worker_daemon.process_next_job(session)
    task = await session.get(Task, response["task_id"], populate_existing=True)
    assert task.status == "FAILED"
    assert task.error_message == "Publish an agent before submitting a task."
    assert [step.status for step in task.steps] == ["FAILED", "SKIPPED", "SKIPPED"]


@pytest.mark.asyncio
async def test_fork_join_retry_after_worker_lease_expires(session, monkeypatch):
    from backend.agent_engine.llm_providers import LLMProviderError, llm_provider_factory
    from backend.db.models import Agent, AgentVersion
    from backend.orchestrator.worker import WorkerDaemonService
    from backend.routers.tasks import SubmitTaskSchema, dag_builder, submit_multi_agent_task

    user = User(full_name="Workflow owner")
    session.add(user)
    await session.flush()
    for name in ("research", "general", "security"):
        agent = Agent(owner_id=user.id, name=name, slug=name, description="Test agent",
                      category=name, status="PUBLISHED")
        session.add(agent)
        await session.flush()
        version = AgentVersion(agent_id=agent.id, version="v1.0.0", system_instructions=name)
        session.add(version)
        await session.flush()
        agent.current_version_id = version.id

    plan = dag_builder.construct_dag_from_intent("Write a guide.")
    # Two independent roots feed one review step.
    plan["edges"][0]["child_node_id"] = plan["nodes"][2]["id"]
    monkeypatch.setattr(dag_builder, "construct_dag_from_intent", lambda _prompt: plan)
    calls = []

    class Provider:
        async def generate_response(self, *, system_instructions, rag_context, **_arguments):
            calls.append((system_instructions, rag_context))
            if len(calls) == 1:
                raise LLMProviderError("Temporary provider failure")
            return {"output_text": f"{system_instructions} result", "total_tokens": 0, "cost_usdc": 0}

    monkeypatch.setattr(llm_provider_factory, "get_provider", lambda _name: Provider())
    response = await submit_multi_agent_task(
        req=SubmitTaskSchema(title="Write a guide", user_prompt="Write a short developer setup guide."),
        user=user, session=session,
    )
    interrupted_job, _ = await queue_service.claim_job_lease(session, "interrupted-worker")
    interrupted_job.lease_expires_at = utc_now() - timedelta(seconds=1)
    await session.commit()
    restarted = WorkerDaemonService("restarted-worker")
    for _ in range(4):
        assert await restarted.process_next_job(session)
    assert not await restarted.process_next_job(session)
    task = await session.get(Task, response["task_id"], populate_existing=True)
    assert task.status == "COMPLETED"
    assert sorted(name for name, _ in calls) == ["general", "research", "research", "security"]
    assert all(context is None for _, context in calls[:-1])
    assert "research result" in calls[-1][1]
    assert "general result" in calls[-1][1]

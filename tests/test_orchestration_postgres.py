"""Concurrent worker integration against a disposable PostgreSQL database."""

import asyncio
import os
import multiprocessing
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.agent_engine.llm_providers import llm_provider_factory
from backend.db.models import Agent, AgentVersion, Base, ExecutionJob, Task, User, utc_now
from backend.orchestrator.worker import WorkerDaemonService
from backend.routers.tasks import SubmitTaskSchema, submit_multi_agent_task

DSN = os.environ.get("ORCHESTRATION_POSTGRES_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="Set ORCHESTRATION_POSTGRES_TEST_DSN to an isolated database")


def run_interrupted_worker(dsn, schema, entered_provider):
    async def run():
        engine = create_async_engine(dsn, connect_args={"server_settings": {"search_path": schema}})
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

        class BlockingProvider:
            async def generate_response(self, **_arguments):
                entered_provider.set()
                await asyncio.Event().wait()

        llm_provider_factory.get_provider = lambda _: BlockingProvider()
        async with factory() as session:
            await WorkerDaemonService("abandoned-process").process_next_job(session)
    asyncio.run(run())


@pytest.mark.asyncio
async def test_two_postgres_workers_run_fork_concurrently_and_recover_a_lost_lease(monkeypatch):
    schema = "orchestration_qa_" + uuid4().hex
    engine = create_async_engine(DSN, connect_args={"server_settings": {"search_path": schema}})
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as connection:
        await connection.execute(text(f"CREATE SCHEMA {schema}"))
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with factory() as session:
            user = User(full_name="QA operator")
            session.add(user)
            await session.flush()
            agent = Agent(owner_id=user.id, name="Documentation", slug="documentation",
                          category="general", description="Local QA fixture", status="PUBLISHED")
            session.add(agent)
            await session.flush()
            version = AgentVersion(agent_id=agent.id, version="v1.0.0", system_instructions="Write a guide.")
            session.add(version)
            await session.flush()
            agent.current_version_id = version.id
            request = SubmitTaskSchema(
                title="Prepare and review a guide", user_prompt="Write a short setup guide.",
                workflow_mode="fork_join", idempotency_key="concurrent-run",
            )
            owner_id = user.id
            await session.commit()

        async def submit():
            async with factory() as session:
                owner = await session.get(User, owner_id)
                return await submit_multi_agent_task(req=request, user=owner, session=session)

        result, duplicate = await asyncio.gather(submit(), submit())
        assert result["task_id"] == duplicate["task_id"]
        assert result["is_duplicate"] != duplicate["is_duplicate"]

        processes = multiprocessing.get_context("spawn")
        entered_provider = processes.Event()
        child = processes.Process(target=run_interrupted_worker, args=(DSN, schema, entered_provider))
        child.start()
        try:
            assert await asyncio.to_thread(entered_provider.wait, 10), "Worker did not enter the provider call."
        finally:
            if child.is_alive():
                child.kill()
            await asyncio.to_thread(child.join, 5)
        assert child.exitcode is not None and child.exitcode != 0

        async with factory() as session:
            abandoned = await session.scalar(select(ExecutionJob).where(ExecutionJob.lease_owner == "abandoned-process"))
            assert abandoned.status == "RUNNING"
            assert abandoned.attempt_count == 1
            abandoned.lease_expires_at = utc_now() - timedelta(seconds=1)
            await session.commit()

        roots = []
        join_contexts = []
        barrier = asyncio.Event()

        class Provider:
            async def generate_response(self, *, user_prompt, rag_context, **kwargs):
                if rag_context is None:
                    roots.append(user_prompt)
                    if len(roots) == 2:
                        barrier.set()
                    await asyncio.wait_for(barrier.wait(), timeout=8)
                    answer = f"root-{roots.index(user_prompt)}"
                else:
                    join_contexts.append(rag_context)
                    answer = "review complete"
                return {"output_text": answer, "total_tokens": 0, "cost_usdc": 0}

        monkeypatch.setattr(llm_provider_factory, "get_provider", lambda _: Provider())

        async def process(name):
            async with factory() as session:
                return await WorkerDaemonService(name).process_next_job(session)

        assert await asyncio.gather(process("one"), process("two")) == [True, True]
        assert len(set(roots)) == 2
        assert await process("review")
        assert not await process("idle")
        assert len(join_contexts) == 1
        assert all(answer in join_contexts[0] for answer in ("root-0", "root-1"))
        async with factory() as session:
            task = await session.get(Task, result["task_id"])
            assert task.status == "COMPLETED"
            jobs = (await session.scalars(select(ExecutionJob))).all()
            assert len(jobs) == 3
            assert sorted(job.attempt_count for job in jobs) == [1, 1, 2]
            assert {job.status for job in jobs} == {"COMPLETED"}
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await engine.dispose()

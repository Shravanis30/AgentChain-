import pytest
import pytest_asyncio
from eth_account import Account
from eth_account.messages import encode_defunct
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.auth_service.auth import auth_service
from backend.db.bootstrap import bootstrap_roles_and_permissions
from backend.db.models import Agent, AgentVersion, Base, Escrow, Role, Task, User, UserRole, Wallet
from backend.db.session import get_db
from backend.main import app


@pytest_asyncio.fixture
async def client_and_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def override_get_db():
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    async with session_factory() as s:
        await bootstrap_roles_and_permissions(s)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, s
    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.mark.asyncio
async def test_email_user_wallet_linking_and_multichain_reverify(client_and_session):
    client, _session = client_and_session
    reg = await client.post("/api/v1/auth/register", json={
        "email": "seamlesstest@example.com",
        "password": "StrongPassword123!",
        "full_name": "Seamless User",
        "role": "AGENT_OWNER",
    })
    assert reg.status_code == 200, reg.text
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    wallet = Account.create()
    msg1 = f"Link wallet to account on 80002"
    sig1 = Account.sign_message(encode_defunct(text=msg1), private_key=wallet.key).signature.hex()
    link1 = await client.post("/api/v1/auth/wallets/link", headers=headers, json={
        "wallet_address": wallet.address, "message": msg1, "signature": sig1, "chain_id": 80002,
    })
    assert link1.status_code == 200, link1.text
    assert link1.json()["wallet"]["is_primary"] is True

    # Re-verifying same wallet on local chain 31337 succeeds cleanly
    msg2 = f"Verify wallet on 31337"
    sig2 = Account.sign_message(encode_defunct(text=msg2), private_key=wallet.key).signature.hex()
    link2 = await client.post("/api/v1/auth/wallets/link", headers=headers, json={
        "wallet_address": wallet.address, "message": msg2, "signature": sig2, "chain_id": 31337,
    })
    assert link2.status_code == 200, link2.text
    assert link2.json()["wallet"]["chain_id"] == 31337


@pytest.mark.asyncio
async def test_validate_does_not_demote_published_agent_and_admin_revenue_disputes(client_and_session):
    client, session = client_and_session

    dev = User(email="dev@example.com", full_name="Dev", is_active=True, is_verified=True)
    admin = User(email="admin@example.com", full_name="Admin", is_active=True, is_verified=True)
    session.add_all([dev, admin])
    await session.flush()

    from sqlalchemy import select
    dev_role = await session.scalar(select(Role).where(Role.name == "AGENT_OWNER"))
    admin_role = await session.scalar(select(Role).where(Role.name == "SUPER_ADMIN"))
    session.add_all([
        UserRole(user_id=dev.id, role_id=dev_role.id),
        UserRole(user_id=admin.id, role_id=admin_role.id),
    ])
    await session.flush()

    agent = Agent(owner_id=dev.id, name="Published Agent", slug="pub-agent", description="Desc", category="research", status="PUBLISHED")
    session.add(agent)
    await session.flush()
    ver = AgentVersion(agent_id=agent.id, version="v1.0.0", system_instructions="Summarize inputs.", model_provider="local", model_name="qwen2.5:1.5b")
    session.add(ver)
    await session.flush()
    agent.current_version_id = ver.id

    task1 = Task(created_by=dev.id, title="Settled Task", user_prompt="Prompt", status="COMPLETED", budget_usdc=10.0)
    task2 = Task(created_by=dev.id, title="Disputed Task", user_prompt="Prompt", status="EXECUTING", budget_usdc=5.0)
    session.add_all([task1, task2])
    await session.flush()

    session.add_all([
        Escrow(task_id=task1.id, buyer_id=dev.id, agent_owner_id=dev.id, client_wallet="0x" + "1" * 40,
               developer_wallet="0x" + "2" * 40, amount_usdc=10.0, chain_id=31337,
               contract_address="0x" + "3" * 40, status="SETTLED"),
        Escrow(task_id=task2.id, buyer_id=dev.id, agent_owner_id=dev.id, client_wallet="0x" + "1" * 40,
               developer_wallet="0x" + "2" * 40, amount_usdc=5.0, chain_id=31337,
               contract_address="0x" + "3" * 40, status="DISPUTED"),
    ])
    await session.commit()

    dev_headers = {"Authorization": f"Bearer {auth_service.create_access_token(dev.id, dev.email, roles=['AGENT_OWNER'])}"}
    admin_headers = {"Authorization": f"Bearer {auth_service.create_access_token(admin.id, admin.email, roles=['SUPER_ADMIN'])}"}

    val = await client.post(f"/api/v1/agents/{agent.id}/validate", headers=dev_headers)
    assert val.status_code == 200
    assert val.json()["new_status"] == "PUBLISHED"

    me_agents = await client.get("/api/v1/agents/me", headers=dev_headers)
    assert me_agents.status_code == 200
    assert me_agents.json()[0]["current_version_id"] == ver.id
    assert me_agents.json()[0]["model_provider"] == "local"

    stats = await client.get("/api/v1/admin/stats", headers=admin_headers)
    assert stats.status_code == 200
    assert stats.json()["published_agents"] == 1
    assert stats.json()["task_escrow_gmv_usdc"] == 10.0

    rev = await client.get("/api/v1/admin/revenue", headers=admin_headers)
    assert rev.status_code == 200
    assert len(rev.json()) == 1
    assert rev.json()[0]["grossRentalUSDC"] == 10.0

    disputes = await client.get("/api/v1/admin/disputes", headers=admin_headers)
    assert disputes.status_code == 200
    assert len(disputes.json()) == 1
    dispute_id = disputes.json()[0]["id"]

    resolved = await client.post(f"/api/v1/admin/disputes/{dispute_id}/resolve", headers=admin_headers, json={"action": "REFUND_BUYER"})
    assert resolved.status_code == 200
    assert resolved.json()["new_status"] == "REFUNDED"


@pytest.mark.asyncio
async def test_idempotent_ledger_and_dispute_lifecycle_with_indexer(client_and_session):
    client, session = client_and_session
    from sqlalchemy import select
    from web3 import Web3
    from backend.blockchain.indexer import (
        DISPUTE_RAISED_TOPIC,
        DISPUTE_RESOLVED_TOPIC,
        indexer_service,
    )
    from backend.financial.ledger import ledger_service

    buyer = User(email="buyer-disp@example.com", full_name="Buyer", is_active=True, is_verified=True)
    dev = User(email="dev-disp@example.com", full_name="Dev", is_active=True, is_verified=True)
    admin = User(email="admin-disp@example.com", full_name="Admin", is_active=True, is_verified=True)
    session.add_all([buyer, dev, admin])
    await session.flush()

    buyer_role = await session.scalar(select(Role).where(Role.name == "USER"))
    dev_role = await session.scalar(select(Role).where(Role.name == "AGENT_OWNER"))
    admin_role = await session.scalar(select(Role).where(Role.name == "SUPER_ADMIN"))
    session.add_all([
        UserRole(user_id=buyer.id, role_id=buyer_role.id),
        UserRole(user_id=dev.id, role_id=dev_role.id),
        UserRole(user_id=admin.id, role_id=admin_role.id),
    ])
    await session.flush()

    # 1. Verify idempotent double-entry ledger settlement prevents duplicate credits
    t_ledger = Task(created_by=buyer.id, title="Idempotent Ledger Task", user_prompt="Test", status="COMPLETED", budget_usdc=100.0)
    session.add(t_ledger)
    await session.flush()

    await ledger_service.record_task_settlement(session, t_ledger.id, dev.id, 100.0, "0x" + "a" * 64)
    replay = await ledger_service.record_task_settlement(session, t_ledger.id, dev.id, 100.0, "0x" + "a" * 64)
    assert replay["idempotent_skip"] is True
    assert float(await ledger_service.get_user_balance(session, dev.id)) == pytest.approx(85.0)

    # 2. Verify buyer raises dispute API -> admin releases to developer (credits 85% once)
    t_api = Task(created_by=buyer.id, title="Dispute Release Task", user_prompt="Test", status="COMPLETED", budget_usdc=20.0)
    session.add(t_api)
    await session.flush()
    escrow_api = Escrow(
        task_id=t_api.id, buyer_id=buyer.id, agent_owner_id=dev.id,
        client_wallet="0x" + "1" * 40, developer_wallet="0x" + "2" * 40,
        amount_usdc=20.0, chain_id=31337, contract_address="0x" + "3" * 40,
        escrow_identifier=Web3.to_hex(Web3.keccak(text=t_api.id)), status="FUNDED",
    )
    session.add(escrow_api)
    await session.commit()

    buyer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(buyer.id, buyer.email, roles=['USER'])}"}
    admin_headers = {"Authorization": f"Bearer {auth_service.create_access_token(admin.id, admin.email, roles=['SUPER_ADMIN'])}"}

    raised = await client.post(
        f"/api/v1/financial/escrows/{escrow_api.id}/dispute",
        headers=buyer_headers,
        json={"reason": "Output did not follow formatting instructions"},
    )
    assert raised.status_code == 200, raised.text
    assert raised.json()["new_status"] == "DISPUTED"

    resolved = await client.post(
        f"/api/v1/admin/disputes/{escrow_api.id}/resolve",
        headers=admin_headers,
        json={"action": "RELEASE_TO_OWNER"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["new_status"] == "SETTLED"
    # Developer balance should now be 85.0 + (20.0 * 0.85 = 17.0) = 102.0
    assert float(await ledger_service.get_user_balance(session, dev.id)) == pytest.approx(102.0)

    # 3. Verify chain indexer handles DISPUTE_RAISED_TOPIC and DISPUTE_RESOLVED_TOPIC (finalStatus=2)
    t_idx = Task(created_by=buyer.id, title="Onchain Indexed Dispute", user_prompt="Test", status="COMPLETED", budget_usdc=10.0)
    session.add(t_idx)
    await session.flush()
    task_bytes32 = Web3.to_hex(Web3.keccak(text=t_idx.id))
    escrow_idx = Escrow(
        task_id=t_idx.id, buyer_id=buyer.id, agent_owner_id=dev.id,
        client_wallet="0x" + "1" * 40, developer_wallet="0x" + "2" * 40,
        amount_usdc=10.0, chain_id=31337, contract_address="0x" + "3" * 40,
        escrow_identifier=task_bytes32, status="FUNDED",
    )
    session.add(escrow_idx)
    await session.commit()

    await indexer_service.process_event_log(session, {
        "topics": [DISPUTE_RAISED_TOPIC, task_bytes32],
        "transactionHash": "0x" + "b" * 64,
        "blockNumber": 42,
        "data": "0x",
    })
    await session.refresh(escrow_idx)
    assert escrow_idx.status == "DISPUTED"

    # Encode DisputeResolved(finalStatus=2 [SETTLED], payoutAmount=8500000)
    resolved_data = "0x" + f"{2:064x}" + f"{8500000:064x}"
    await indexer_service.process_event_log(session, {
        "topics": [DISPUTE_RESOLVED_TOPIC, task_bytes32],
        "transactionHash": "0x" + "c" * 64,
        "blockNumber": 45,
        "data": resolved_data,
    })
    await session.refresh(escrow_idx)
    assert escrow_idx.status == "SETTLED"
    # Developer balance should now be 102.0 + 8.5 = 110.5
    assert float(await ledger_service.get_user_balance(session, dev.id)) == pytest.approx(110.5)


@pytest.mark.asyncio
async def test_agent_subscription_history_and_buyer_escrow_release(client_and_session):
    from datetime import datetime, timezone
    from sqlalchemy import select
    from web3 import Web3
    from backend.financial.ledger import ledger_service

    client, session = client_and_session

    role_user = (await session.execute(select(Role).where(Role.name == "USER"))).scalar_one()
    role_dev = (await session.execute(select(Role).where(Role.name == "AGENT_OWNER"))).scalar_one()

    buyer = User(email="subbuyer@example.com", password_hash="x", is_active=True)
    dev = User(email="subowner@example.com", password_hash="x", is_active=True)
    session.add_all([buyer, dev])
    await session.flush()
    session.add_all([
        UserRole(user_id=buyer.id, role_id=role_user.id),
        UserRole(user_id=dev.id, role_id=role_dev.id),
    ])

    agent1 = Agent(owner_id=dev.id, name="CS Agent 1", slug="cs-agent-1", description="Support agent", category="SUPPORT", status="PUBLISHED")
    agent2 = Agent(owner_id=dev.id, name="Other Agent 2", slug="other-agent-2", description="Other agent", category="RESEARCH", status="PUBLISHED")
    session.add_all([agent1, agent2])
    await session.flush()

    v1 = AgentVersion(agent_id=agent1.id, version="1.0.0", system_instructions="Help customers", is_active=True)
    v2 = AgentVersion(agent_id=agent2.id, version="1.0.0", system_instructions="Do research", is_active=True)
    session.add_all([v1, v2])
    await session.flush()

    buyer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(buyer.id, buyer.email, roles=['USER'])}"}
    await session.commit()

    # 1. Unsubscribed initially
    sub0 = await client.get(f"/api/v1/agents/{agent1.id}/subscription", headers=buyer_headers)
    assert sub0.status_code == 200, sub0.text
    assert sub0.json()["has_active_subscription"] is False
    assert sub0.json()["locked_escrows"] == []

    # 2. Fund an escrow for agent1 & add task history rows for agent1 and agent2
    t1 = Task(
        created_by=buyer.id,
        agent_version_id=v1.id,
        title="Seat change inquiry",
        user_prompt="Can I change my seat to 14A?",
        final_output="Yes, window seat 14A is available.",
        status="COMPLETED",
        budget_usdc=20.0,
    )
    t2 = Task(
        created_by=buyer.id,
        agent_version_id=v2.id,
        title="Other agent run",
        user_prompt="Summarize market trends",
        final_output="Summary complete.",
        status="COMPLETED",
        budget_usdc=10.0,
    )
    session.add_all([t1, t2])
    await session.flush()

    escrow = Escrow(
        task_id=t1.id,
        buyer_id=buyer.id,
        agent_owner_id=dev.id,
        client_wallet="0x" + "1" * 40,
        developer_wallet="0x" + "2" * 40,
        amount_usdc=20.0,
        chain_id=31337,
        contract_address="0x" + "3" * 40,
        escrow_identifier=Web3.to_hex(Web3.keccak(text=t1.id)),
        status="FUNDED",
        funded_at=datetime.now(timezone.utc),
    )
    session.add(escrow)
    await session.commit()

    # 3. Subscribed check shows active timer + locked escrow
    sub1 = await client.get(f"/api/v1/agents/{agent1.id}/subscription", headers=buyer_headers)
    assert sub1.status_code == 200, sub1.text
    sub1_data = sub1.json()
    assert sub1_data["has_active_subscription"] is True
    assert sub1_data["source"] == "escrow_hire"
    assert sub1_data["remaining_seconds"] > 0
    assert len(sub1_data["locked_escrows"]) == 1
    assert sub1_data["locked_escrows"][0]["id"] == escrow.id

    # 4. Agent-filtered history returns only agent1's prompts/outputs
    hist = await client.get(f"/api/v1/tasks/my?agent_id={agent1.id}", headers=buyer_headers)
    assert hist.status_code == 200, hist.text
    hist_items = hist.json()
    assert len(hist_items) == 1
    assert hist_items[0]["user_prompt"] == "Can I change my seat to 14A?"
    assert hist_items[0]["final_output"] == "Yes, window seat 14A is available."

    # 5. Buyer explicitly sends locked money to the owner
    rel = await client.post(f"/api/v1/financial/escrows/{escrow.id}/release", headers=buyer_headers)
    assert rel.status_code == 200, rel.text
    rel_data = rel.json()
    assert rel_data["status"] == "success"
    assert rel_data["new_status"] == "SETTLED"
    assert float(await ledger_service.get_user_balance(session, dev.id)) == pytest.approx(17.0)

    # 6. Locked escrows list is now empty, while active 24h access timer stays active
    sub2 = await client.get(f"/api/v1/agents/{agent1.id}/subscription", headers=buyer_headers)
    assert sub2.status_code == 200, sub2.text
    assert sub2.json()["locked_escrows"] == []
    assert sub2.json()["has_active_subscription"] is True


@pytest.mark.asyncio
async def test_multi_agent_dag_collaboration_wallet_charge_and_admin_cleanup(client_and_session, monkeypatch):
    from sqlalchemy import select
    from backend.agent_engine.llm_providers import llm_provider_factory
    from backend.financial.ledger import ledger_service
    from backend.orchestrator.worker import WorkerDaemonService

    client, session = client_and_session

    role_user = (await session.execute(select(Role).where(Role.name == "USER"))).scalar_one()
    role_dev = (await session.execute(select(Role).where(Role.name == "AGENT_OWNER"))).scalar_one()
    role_admin = (await session.execute(select(Role).where(Role.name == "SUPER_ADMIN"))).scalar_one()

    buyer = User(email="dagbuyer@example.com", full_name="Shravani Salunke", password_hash="x", is_active=True)
    owner_a = User(email="ownera@example.com", full_name="Yukta Shivadey", password_hash="x", is_active=True)
    owner_b = User(email="ownerb@example.com", full_name="Prathamesh Patil", password_hash="x", is_active=True)
    admin = User(email="dagadmin@example.com", full_name="Dr. Priya Shelke", password_hash="x", is_active=True)
    session.add_all([buyer, owner_a, owner_b, admin])
    await session.flush()
    buyer_id, owner_a_id, owner_b_id = buyer.id, owner_a.id, owner_b.id
    session.add_all([
        UserRole(user_id=buyer.id, role_id=role_user.id),
        UserRole(user_id=owner_a.id, role_id=role_dev.id),
        UserRole(user_id=owner_b.id, role_id=role_dev.id),
        UserRole(user_id=admin.id, role_id=role_admin.id),
        Wallet(user_id=owner_a.id, address="0x" + "a" * 40, chain_id=31337, is_primary=True, is_verified=True),
        Wallet(user_id=owner_b.id, address="0x" + "b" * 40, chain_id=31337, is_primary=True, is_verified=True),
    ])

    ag_a = Agent(owner_id=owner_a.id, name="Research Specialist", slug="research-spec", description="Researches", category="research", price_per_call_usdc=1.0, status="PUBLISHED")
    ag_b = Agent(owner_id=owner_b.id, name="Coding Specialist", slug="coding-spec", description="Codes", category="coding", price_per_call_usdc=2.0, status="PUBLISHED")
    session.add_all([ag_a, ag_b])
    await session.flush()

    v_a = AgentVersion(agent_id=ag_a.id, version="v1.0.0", system_instructions="Research specialist", is_active=True)
    v_b = AgentVersion(agent_id=ag_b.id, version="v1.0.0", system_instructions="Coding specialist", is_active=True)
    session.add_all([v_a, v_b])
    await session.flush()
    ag_a.current_version_id = v_a.id
    ag_b.current_version_id = v_b.id
    ag_b_id = ag_b.id
    await session.commit()

    buyer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(buyer.id, buyer.email, roles=['USER'])}"}
    admin_headers = {"Authorization": f"Bearer {auth_service.create_access_token(admin.id, admin.email, roles=['SUPER_ADMIN'])}"}

    # 1. Single-agent Marketplace detail returns real owner_name & owner_address
    detail_resp = await client.get(f"/api/v1/marketplace/agents/{ag_a.id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["owner_name"] == "Yukta Shivadey"
    assert detail_resp.json()["owner_address"] == "0x" + "a" * 40

    # 2. Insufficient wallet balance blocks wallet-charged DAG (402)
    fail_sub = await client.post("/api/v1/tasks/submit", headers=buyer_headers, json={
        "title": "Collab Goal",
        "user_prompt": "Analyze smart contract and write fix",
        "workflow_mode": "fork_join",
        "agent_version_ids": [v_a.id, v_b.id],
        "charge_wallet": True,
    })
    assert fail_sub.status_code == 402

    # 3. Top up buyer spending wallet and submit Fork-Join DAG
    top = await client.post("/api/v1/financial/topup", headers=buyer_headers, json={"amount_usdc": 10.0})
    assert top.status_code == 200
    assert top.json()["spending_balance_usdc"] == pytest.approx(10.0)

    ok_sub = await client.post("/api/v1/tasks/submit", headers=buyer_headers, json={
        "title": "Collab Goal",
        "user_prompt": "Analyze smart contract and write fix",
        "workflow_mode": "fork_join",
        "agent_version_ids": [v_a.id, v_b.id],
        "charge_wallet": True,
    })
    assert ok_sub.status_code == 200, ok_sub.text
    # Node assignment: [v_a (1.0), v_b (2.0), v_a (1.0)] -> 4.00 USDC deducted from 10.00 -> 6.00 left
    assert ok_sub.json()["budget_usdc"] == pytest.approx(4.0)
    assert await ledger_service.get_buyer_balance(session, buyer_id) == pytest.approx(6.0)

    # 4. Run concurrent Ready-Set execution across both agents
    seen_prompts = []

    class FakeProvider:
        async def generate_response(self, **kwargs):
            seen_prompts.append((kwargs["system_instructions"], kwargs["rag_context"]))
            return {"output_text": f"Output by {kwargs['system_instructions']}", "total_tokens": 12, "cost_usdc": 0.01}

    monkeypatch.setattr(llm_provider_factory, "get_provider", lambda _p: FakeProvider())
    worker = WorkerDaemonService("test-collab-worker")
    # Batch 1 executes R0 (node 1 + node 2) concurrently; Batch 2 executes R1 (node 3) with parent context
    assert await worker.process_ready_batch(session)
    assert await worker.process_ready_batch(session)

    t_detail = await client.get(f"/api/v1/tasks/{ok_sub.json()['task_id']}", headers=buyer_headers)
    assert t_detail.status_code == 200
    t_json = t_detail.json()
    assert t_json["status"] == "COMPLETED"
    assert [s["agent_name"] for s in t_json["steps"]] == ["Research Specialist", "Coding Specialist", "Research Specialist"]
    assert [s["owner_name"] for s in t_json["steps"]] == ["Yukta Shivadey", "Prathamesh Patil", "Yukta Shivadey"]
    # Final synthesis step received outputs from both collaborating R0 agents
    assert "Output by Research specialist" in seen_prompts[-1][1]
    assert "Output by Coding specialist" in seen_prompts[-1][1]

    # 5. Multi-agent owners credited exact 85% share of their node fees
    assert await ledger_service.get_user_balance(session, owner_a_id) == pytest.approx(2.0 * 0.85)
    assert await ledger_service.get_user_balance(session, owner_b_id) == pytest.approx(2.0 * 0.85)

    # 6. Admin can list and remove agents/users cleanly
    all_ags = await client.get("/api/v1/admin/agents", headers=admin_headers)
    assert all_ags.status_code == 200
    assert any(a["id"] == ag_b_id for a in all_ags.json())

    del_ag = await client.delete(f"/api/v1/admin/agents/{ag_b_id}", headers=admin_headers)
    assert del_ag.status_code == 200

    del_usr = await client.delete(f"/api/v1/admin/users/{owner_b_id}", headers=admin_headers)
    assert del_usr.status_code == 200


@pytest.mark.asyncio
async def test_workspace_can_only_be_deployed_once_per_agent(client_and_session):
    from backend.db.models import WorkspaceContainer
    client, session = client_and_session

    reg = await client.post("/api/v1/auth/register", json={
        "email": "deployonce@example.com",
        "password": "StrongPassword123!",
        "full_name": "Deploy Once User",
        "role": "AGENT_OWNER",
    })
    assert reg.status_code == 200
    token = reg.json()["access_token"]
    owner_id = reg.json()["user_id"]
    headers = {"Authorization": f"Bearer {token}"}

    ag_res = await client.post("/api/v1/agents", headers=headers, json={
        "name": "GPT Researcher Single Deploy",
        "slug": "gpt-researcher-single",
        "description": "Research agent",
        "category": "research",
        "price_per_call_usdc": 0.5,
        "pricing_model": "pay_per_call",
        "initial_version": {
            "version": "v1.0.0",
            "system_instructions": "Research carefully",
            "model_provider": "openai",
            "model_name": "gpt-4o",
            "source_type": "REPO_BACKED",
            "source_repo": "Shravanis30/gpt-researcher",
            "source_ref": "main",
        },
    })
    assert ag_res.status_code in (200, 201), ag_res.text
    agent_id = ag_res.json()["agent_id"]

    # Record a failed ERROR workspace first: retry should still be allowed
    err_ws = WorkspaceContainer(
        id="ws-failed-attempt",
        owner_id=owner_id,
        agent_id=agent_id,
        resource_tier="MEDIUM",
        pricing_mode="PER_HOUR",
        rate_usdc=15.0,
        status="ERROR",
        ram_usage_mb=1024,
    )
    session.add(err_ws)
    await session.commit()

    # Now record a live RUNNING workspace for that agent
    live_ws = WorkspaceContainer(
        id="ws-live-deployed",
        owner_id=owner_id,
        agent_id=agent_id,
        resource_tier="MEDIUM",
        pricing_mode="PER_HOUR",
        rate_usdc=15.0,
        status="RUNNING",
        ram_usage_mb=1024,
    )
    session.add(live_ws)
    await session.commit()

    # Attempting to deploy again via /workspaces or /deploy-github must return 409 Conflict
    dup_ws = await client.post("/api/v1/workspaces", headers=headers, json={
        "agent_id": agent_id,
        "resource_tier": "MEDIUM",
        "pricing_mode": "PER_HOUR",
        "rate_usdc": 15.0,
    })
    assert dup_ws.status_code == 409

    dup_gh = await client.post("/api/v1/workspaces/deploy-github", headers=headers, json={
        "repo_full_name": "Shravanis30/gpt-researcher",
        "branch": "main",
        "resource_tier": "MEDIUM",
        "pricing_mode": "PER_HOUR",
        "rate_usdc": 15.0,
    })
    assert dup_gh.status_code == 409

    # GET /agents/me and /workspaces/me include source_repo metadata
    my_ags = await client.get("/api/v1/agents/me", headers=headers)
    assert my_ags.status_code == 200
    assert my_ags.json()[0]["source_repo"] == "Shravanis30/gpt-researcher"

    my_ws = await client.get("/api/v1/workspaces/me", headers=headers)
    assert my_ws.status_code == 200
    live_items = [w for w in my_ws.json() if w["id"] == "ws-live-deployed"]
    assert live_items and live_items[0]["source_repo"] == "Shravanis30/gpt-researcher"


def test_github_client_read_source_archive_handles_large_repo_assets():
    import io
    import tarfile
    from backend.build_engine.github_client import GitHubClient

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in [
            ("repo-sha/Dockerfile", b"FROM python:3.11-slim\n"),
            ("repo-sha/main.py", b"print('ok')\n"),
            ("repo-sha/docs/large_demo.bin", b"\x00" * (3 * 1024 * 1024)),
        ]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

    files = GitHubClient._read_source_archive(buf.getvalue())
    assert files == {"Dockerfile": "FROM python:3.11-slim\n", "main.py": "print('ok')\n"}


@pytest.mark.asyncio
async def test_workspace_cloud_fallback_builds_and_runs_without_docker(client_and_session, monkeypatch):
    from backend.config import settings
    from backend.build_engine.queue import build_queue
    from backend.build_engine.worker import BuildWorker
    from backend.build_engine.github_client import github_client
    from backend.github.installation_client import installation_client
    from backend.workspaces.docker_client import is_docker_available as _orig_docker

    client, session = client_and_session
    reg = await client.post("/api/v1/auth/register", json={
        "email": "cloudfallback@example.com",
        "password": "StrongPassword123!",
        "full_name": "Cloud User",
        "role": "AGENT_OWNER",
    })
    assert reg.status_code == 200
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    owner_id = reg.json()["user_id"]

    # Mock GitHub installation & clone + disable Docker + enable CLOUD_FALLBACK
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "WORKSPACE_CLOUD_FALLBACK", True)
    import backend.workspaces.docker_client as docker_mod
    monkeypatch.setattr(docker_mod, "is_docker_available", lambda: (False, "No docker socket"))
    monkeypatch.setattr(installation_client, "_is_mock_id", lambda _id: False)

    from backend.db.models import GitHubInstallation, utc_now
    session.add(GitHubInstallation(
        id="inst-row-cloud",
        user_id=owner_id,
        installation_id="999111",
        account_login="yuktashivadey99-collab",
        account_type="User",
        verified_at=utc_now(),
    ))
    await session.commit()

    # Use existing agent without docker build via POST /api/v1/workspaces
    ag_res = await client.post("/api/v1/agents", headers=headers, json={
        "name": "Agent Service Toolkit Cloud",
        "slug": "agent-service-toolkit-cloud",
        "description": "Cloud fallback test agent",
        "category": "general",
        "price_per_call_usdc": 0.5,
        "pricing_model": "pay_per_call",
        "initial_version": {
            "version": "v1.0.0",
            "system_instructions": "Assist user cleanly",
            "model_provider": "openai",
            "model_name": "gpt-4o",
            "source_type": "PROMPT_ONLY",
        },
    })
    assert ag_res.status_code in (200, 201), ag_res.text
    agent_id = ag_res.json()["agent_id"]

    ws_res = await client.post("/api/v1/workspaces", headers=headers, json={
        "agent_id": agent_id,
        "resource_tier": "MEDIUM",
        "pricing_mode": "PER_HOUR",
        "rate_usdc": 15.0,
    })
    assert ws_res.status_code == 201, ws_res.text
    ws_data = ws_res.json()
    assert ws_data["status"] == "RUNNING"
    assert ws_data["docker_container_id"].startswith("cloud-")

    poll_ws = await client.get(f"/api/v1/workspaces/{ws_data['id']}")
    assert poll_ws.status_code == 200
    assert poll_ws.json()["status"] == "RUNNING"

    logs_res = await client.get(f"/api/v1/workspaces/{ws_data['id']}/logs", headers=headers)
    assert logs_res.status_code == 200
    assert "Cloud Runtime" in logs_res.json()["logs"]

    stop_res = await client.post(f"/api/v1/workspaces/{ws_data['id']}/stop", headers=headers)
    assert stop_res.status_code == 200

    # Verify BuildWorker CLOUD_RUNTIME SHA-256 fallback digest when docker unavailable
    async def fake_fetch(repo, ref="main", installation_id=None):
        return {"README.md": "# Agent Toolkit", "main.py": "print('hello')"}

    monkeypatch.setattr(github_client, "fetch_repository_files", fake_fetch)
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker as _asm
    from backend.db.models import AgentBuild, AgentVersion, BuildJob, WorkspaceContainer
    import backend.build_engine.worker as worker_mod

    test_session_maker = _asm(session.bind, expire_on_commit=False, class_=AsyncSession)
    monkeypatch.setattr(worker_mod, "AsyncSessionLocal", test_session_maker)

    ver = (await session.execute(select(AgentVersion).where(AgentVersion.agent_id == agent_id))).scalar_one()
    job = BuildJob(
        id="job-cloud-fallback-1",
        agent_id=agent_id,
        agent_version_id=ver.id,
        owner_id=owner_id,
        source_repo="yuktashivadey99-collab/agent-service-toolkit",
        source_ref="main",
        installation_id="999111",
        status="BUILDING",
    )
    pending_ws = WorkspaceContainer(
        id="ws-cloud-pending-1",
        owner_id=owner_id,
        agent_id=agent_id,
        resource_tier="MEDIUM",
        pricing_mode="PER_HOUR",
        rate_usdc=15.0,
        status="PROVISIONING",
        ram_usage_mb=1024,
    )
    session.add_all([job, pending_ws])
    await session.commit()

    job_id = job.id
    await BuildWorker("test-cloud-worker").process_build_job(job)

    session.expire_all()
    build_rec = (await session.execute(select(AgentBuild).where(AgentBuild.build_job_id == job_id))).scalar_one()
    assert build_rec.status == "SUCCEEDED"
    assert build_rec.build_strategy == "CLOUD_RUNTIME"
    assert build_rec.image_digest.startswith("cloud://")
    updated_ws = (await session.execute(select(WorkspaceContainer).where(WorkspaceContainer.id == "ws-cloud-pending-1"))).scalar_one()
    assert updated_ws.status == "RUNNING"
    assert updated_ws.docker_container_id.startswith("cloud-")
    assert callable(_orig_docker)


@pytest.mark.asyncio
async def test_demo_topup_respects_production_opt_in_flag(client_and_session, monkeypatch):
    from backend.config import settings

    client, _session = client_and_session
    reg = await client.post("/api/v1/auth/register", json={
        "email": "topupguard@example.com",
        "password": "StrongPassword123!",
        "full_name": "Topup Guard User",
        "role": "AGENT_OWNER",
    })
    assert reg.status_code == 200
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "ALLOW_DEMO_TOPUP", False)
    blocked = await client.post("/api/v1/financial/topup", headers=headers, json={"amount_usdc": 25.0})
    assert blocked.status_code == 403

    monkeypatch.setattr(settings, "ALLOW_DEMO_TOPUP", True)
    allowed = await client.post("/api/v1/financial/topup", headers=headers, json={"amount_usdc": 25.0})
    assert allowed.status_code == 200
    assert allowed.json()["spending_balance_usdc"] == pytest.approx(25.0)

    # Verify PostgreSQL-safe column length for composite reference_id strings (topup:uuid:hex, dag-settle:uuid)
    from backend.db.models import LedgerEntry
    assert LedgerEntry.__table__.c.reference_id.type.length >= 128


@pytest.mark.asyncio
async def test_admin_workspaces_live_cpu_and_tenant_identity(client_and_session):
    from sqlalchemy import select
    from backend.db.models import Agent, Role, User, UserRole, Wallet, WorkspaceContainer

    client, session = client_and_session
    role_admin = (await session.execute(select(Role).where(Role.name == "SUPER_ADMIN"))).scalar_one()
    role_owner = (await session.execute(select(Role).where(Role.name == "AGENT_OWNER"))).scalar_one()

    admin = User(email="ws-admin@agentchain.ai", full_name="WS Admin")
    siwe_tenant = User(full_name="Payal Salunkhe")
    session.add_all([admin, siwe_tenant])
    await session.flush()

    session.add_all([
        UserRole(user_id=admin.id, role_id=role_admin.id),
        UserRole(user_id=siwe_tenant.id, role_id=role_owner.id),
        Wallet(user_id=siwe_tenant.id, address="0x" + "7" * 40, chain_id=80002, is_primary=True, is_verified=True),
    ])
    ag = Agent(owner_id=siwe_tenant.id, name="Research Synthesis Agent", slug="research-ws-cpu", description="Desc", category="research", status="PUBLISHED")
    session.add(ag)
    await session.flush()

    ws_running = WorkspaceContainer(
        id="ws-live-running-1",
        owner_id=siwe_tenant.id,
        agent_id=ag.id,
        docker_container_id="cloud-live-123",
        resource_tier="MEDIUM",
        pricing_mode="PER_HOUR",
        rate_usdc=5.0,
        status="RUNNING",
        cpu_usage_percent=0.0,
        ram_usage_mb=1024,
    )
    ws_err = WorkspaceContainer(
        id="ws-live-err-2",
        owner_id=siwe_tenant.id,
        agent_id=ag.id,
        docker_container_id="cloud-err-456",
        resource_tier="MEDIUM",
        pricing_mode="PER_HOUR",
        rate_usdc=5.0,
        status="ERROR",
        cpu_usage_percent=12.0,
        ram_usage_mb=1024,
    )
    session.add_all([ws_running, ws_err])
    await session.commit()

    admin_headers = {"Authorization": f"Bearer {auth_service.create_access_token(admin.id, admin.email, roles=['SUPER_ADMIN'])}"}
    resp = await client.get("/api/v1/admin/workspaces", headers=admin_headers)
    assert resp.status_code == 200
    rows = {r["id"]: r for r in resp.json()}
    assert rows["ws-live-running-1"]["cpuPercent"] > 0.0
    assert rows["ws-live-err-2"]["cpuPercent"] == 0.0
    assert rows["ws-live-running-1"]["tenantEmail"] == "Payal Salunkhe"

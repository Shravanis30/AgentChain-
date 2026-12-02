import asyncio, json, os
from pathlib import Path
from tempfile import mkdtemp
from web3 import Web3
from eth_account import Account
from sqlalchemy import select

url = "http://127.0.0.1:18546"
w3 = Web3(Web3.HTTPProvider(url))
assert w3.eth.chain_id == 31337
owner, client, developer, staker, dao = w3.eth.accounts[:5]
artifacts = Path("contracts/artifacts/src")
def deploy(name, *args):
    artifact = json.loads((artifacts / f"{name}.sol" / f"{name}.json").read_text())
    receipt = tx(w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"]).constructor(*args), owner)
    print("Deployed", name, receipt.contractAddress, Web3.to_hex(receipt.transactionHash))
    return w3.eth.contract(address=receipt.contractAddress, abi=artifact["abi"])
def tx(call, sender):
    receipt = w3.eth.wait_for_transaction_receipt(call.transact({"from": sender}))
    assert receipt.status == 1
    return receipt
token = deploy("MockUSDC")
registry = deploy("AgentRegistry")
oracle = Account.create()
w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction(
    {"from": owner, "to": oracle.address, "value": w3.to_wei(1, "ether")}
))
market = deploy("AgentMarketplace", token.address, dao, staker, oracle.address)
db = Path(mkdtemp(prefix="agentchain-indexer-db-")) / "verify.sqlite3"
os.environ.update(POLYGON_RPC_URL=url, CHAIN_ID="31337", MARKETPLACE_CONTRACT_ADDRESS=market.address,
                  CONFIRMATION_DEPTH="2", BLOCKCHAIN_INDEXER_ENABLED="true", INDEXER_START_BLOCK="1", REDIS_URL="",
                  SETTLEMENT_ORACLE_PRIVATE_KEY=oracle.key.hex(), DATABASE_URL=f"sqlite+aiosqlite:///{db}")
from backend.blockchain.indexer import indexer_service
from backend.db.models import Agent, AgentVersion, Escrow, LedgerEntry, Task, User, Wallet
from backend.db.session import async_session_factory, init_db
from backend.agent_engine.llm_providers import llm_provider_factory
from backend.auth_service.auth import auth_service
from backend.blockchain.indexer import BlockchainIndexerService
from backend.blockchain.transaction_service import BlockchainTransactionService
from backend.db.bootstrap import bootstrap_roles_and_permissions
from backend.main import app
from backend.orchestrator.worker import WorkerDaemonService
from httpx import ASGITransport, AsyncClient

async def main():
    await init_db()
    wrong_network = BlockchainTransactionService()
    wrong_network.chain_id = 80002
    initial_nonce = w3.eth.get_transaction_count(oracle.address)
    try:
        await wrong_network.send_signed_transaction({"to": market.address, "value": 0}, oracle)
    except RuntimeError as exc:
        assert "does not match the configured network" in str(exc)
    else:
        raise AssertionError("Settlement signer accepted a mismatched chain")
    assert w3.eth.get_transaction_count(oracle.address) == initial_nonce
    print("PASS wrong RPC chain rejected before signing")

    keys = [Web3.keccak(text=f"AgentChain QA {market.address} {n}") for n in range(2)]
    async with async_session_factory() as session:
        user = User(full_name="Local chain verification")
        session.add(user)
        await session.flush()
        tasks = [Task(created_by=user.id, title=name, user_prompt="Local contract verification") for name in ["Settle", "Refund"]]
        session.add_all(tasks)
        await session.flush()
        for task, key in zip(tasks, keys):
            session.add(Escrow(task_id=task.id, agent_owner_id=user.id, client_wallet=client,
                               developer_wallet=developer, amount_usdc=100, contract_address=market.address,
                               escrow_identifier=Web3.to_hex(key), chain_id=31337))
        await session.commit()

    tx(token.functions.mint(client, 200_000_000), owner)
    assert token.functions.balanceOf(client).call() == 200_000_000
    tx(token.functions.approve(market.address, 200_000_000), client)
    funded = [tx(market.functions.lockTaskEscrow(key, developer, 100_000_000, 60), client) for key in keys]
    print("Funding", *[Web3.to_hex(r.transactionHash) for r in funded])
    await indexer_service.scan_blocks()
    async with async_session_factory() as session:
        assert list((await session.scalars(select(Escrow.status))).all()) == ["CREATED", "CREATED"]
    w3.provider.make_request("anvil_mine", ["0x2"])
    await indexer_service.scan_blocks()
    async with async_session_factory() as session:
        rows = (await session.scalars(select(Escrow))).all()
        assert {row.deposit_tx_hash for row in rows} == {Web3.to_hex(r.transactionHash) for r in funded}
        assert {row.status for row in rows} == {"FUNDED"}
    unauthorized_hash = market.functions.settleTaskEscrow(keys[0], Web3.keccak(text="QA proof")).transact(
        {"from": client, "gas": 300_000}
    )
    assert w3.eth.wait_for_transaction_receipt(unauthorized_hash).status == 0
    w3.provider.make_request("anvil_mine", ["0x2"])
    await indexer_service.scan_blocks()
    async with async_session_factory() as session:
        assert list((await session.scalars(select(Escrow.status))).all()) == ["FUNDED", "FUNDED"]
        assert not (await session.scalars(select(LedgerEntry))).all()
    print("PASS reverted settlement left funding and the ledger intact")
    settled = tx(market.functions.settleTaskEscrow(keys[0], Web3.keccak(text="QA proof")), owner)
    assert [token.functions.balanceOf(who).call() for who in (developer, staker, dao)] == [85_000_000, 10_000_000, 5_000_000]
    w3.provider.make_request("evm_increaseTime", [61])
    w3.provider.make_request("evm_mine", [])
    refunded = tx(market.functions.refundExpiredEscrow(keys[1]), client)
    assert token.functions.balanceOf(client).call() == 100_000_000
    w3.provider.make_request("anvil_mine", ["0x2"])
    await indexer_service.scan_blocks()
    await indexer_service.scan_blocks()
    async with async_session_factory() as session:
        rows = {row.status: row for row in (await session.scalars(select(Escrow))).all()}
        assert rows["SETTLED"].settlement_tx_hash == Web3.to_hex(settled.transactionHash)
        assert rows["REFUNDED"].refund_tx_hash == Web3.to_hex(refunded.transactionHash)
        balances = sorted(await session.scalars(select(LedgerEntry.amount)))
        assert balances == [5,10,85], balances
    print("Settlement", Web3.to_hex(settled.transactionHash))
    print("Refund", Web3.to_hex(refunded.transactionHash))
    print("PASS chain 31337, exact token distribution, confirmations, refund, persisted receipts and ledger")

    # Prepare a paid task through the authenticated API, then fund exactly its returned intent.
    class Provider:
        async def generate_response(self, **_arguments):
            return {"output_text": "[Anvil verification provider] Local execution completed.",
                    "total_tokens": 0, "cost_usdc": 0}
    llm_provider_factory.get_provider = lambda _name: Provider()

    async with async_session_factory() as session:
        await bootstrap_roles_and_permissions(session)
        buyer = User(full_name="Paid task buyer")
        seller = User(full_name="Paid task developer")
        session.add_all([buyer, seller])
        await session.flush()
        from backend.db.models import Role, UserRole
        role = await session.scalar(select(Role).where(Role.name == "USER"))
        session.add_all([
            UserRole(user_id=buyer.id, role_id=role.id),
            Wallet(user_id=buyer.id, address=client.lower(), chain_id=31337),
            Wallet(user_id=seller.id, address=developer.lower(), chain_id=31337),
        ])
        agent = Agent(owner_id=seller.id, name="Local documentation", slug="paid-qa-docs",
                      description="Anvil fixture", category="general", status="PUBLISHED")
        session.add(agent)
        await session.flush()
        version = AgentVersion(agent_id=agent.id, version="v1.0.0", system_instructions="Write a guide.")
        session.add(version)
        await session.flush()
        agent.current_version_id = version.id
        buyer_token = auth_service.create_access_token(buyer.id)
        version_id = version.id
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                           headers={"Authorization": f"Bearer {buyer_token}"}) as api:
        preparation = await api.post("/api/v1/tasks/submit", json={
            "title": "Anvil paid task", "user_prompt": "Write a local setup guide.",
            "workflow_mode": "single", "budget_usdc": 10,
            "escrow_client_wallet": client, "agent_version_id": version_id,
        })
        assert preparation.status_code == 200, preparation.text
        task_id = preparation.json()["task_id"]
        intent = preparation.json()["escrow"]
        assert intent["chain_id"] == 31337 and intent["status"] == "CREATED"
        worker = WorkerDaemonService("anvil-qa")
        async with async_session_factory() as session:
            assert not await worker.process_next_job(session)
        tx(token.functions.approve(market.address, 10_000_000), client)
        deposit = tx(market.functions.lockTaskEscrow(
            intent["identifier"], developer, 10_000_000, 60,
        ), client)
        w3.provider.make_request("anvil_mine", ["0x2"])
        # Recreate the indexer to verify its persisted cursor survives a restart.
        indexer = BlockchainIndexerService()
        await indexer.scan_blocks()
        async with async_session_factory() as session:
            assert await worker.process_next_job(session)
        pending = (await api.get(f"/api/v1/tasks/{task_id}")).json()["escrow"]
        assert pending["settlement_tx_hash"], pending
        receipt = w3.eth.wait_for_transaction_receipt(pending["settlement_tx_hash"])
        assert receipt.status == 1
        w3.provider.make_request("anvil_mine", ["0x2"])
        await indexer.scan_blocks()
        readback = (await api.get(f"/api/v1/tasks/{task_id}")).json()
        assert readback["status"] == "COMPLETED", readback
        assert readback["escrow"]["status"] == "SETTLED", readback["escrow"]
        assert readback["escrow"]["deposit_tx_hash"] == Web3.to_hex(deposit.transactionHash)
        paid_receipt = w3.eth.get_transaction_receipt(readback["escrow"]["settlement_tx_hash"])
        assert paid_receipt.status == 1
        history = (await api.get("/api/v1/financial/escrows")).json()
        assert history[0]["settlement_tx_hash"] == Web3.to_hex(paid_receipt.transactionHash)
        print("Paid task", task_id, "funded", Web3.to_hex(deposit.transactionHash),
              "settled", Web3.to_hex(paid_receipt.transactionHash))

asyncio.run(main())

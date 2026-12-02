"""Prepare the isolated AgentChain demonstration against a loopback Anvil node."""

import argparse
import asyncio
import json
import os
import shlex
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from eth_account import Account
from web3 import Web3

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / ".env.demo-runtime"
RPC = "http://127.0.0.1:18546"
MODEL = "qwen2.5:1.5b"
SLUG = "local-research-brief"


def write_environment(path, values):
    temp = path.with_suffix(".tmp")
    temp.write_text("".join(f"{key}={shlex.quote(str(value))}\n" for key, value in values.items()))
    temp.chmod(0o600)
    temp.replace(path)


def clone_database(source, target):
    if target.exists():
        return
    if not source.is_file():
        raise SystemExit("The existing SQLite database is required to preserve local GitHub connections.")
    with sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True) as old, sqlite3.connect(target) as new:
        old.backup(new)


def prepare_chain(buyer):
    assert urlsplit(RPC).hostname == "127.0.0.1"
    w3 = Web3(Web3.HTTPProvider(RPC, request_kwargs={"timeout": 10}))
    if w3.eth.chain_id != 31337:
        raise SystemExit("Demo setup requires Anvil chain 31337 on loopback.")
    deployer, _, seller, staker, dao = w3.eth.accounts[:5]
    buyer = Web3.to_checksum_address(buyer) if buyer else deployer

    def contract_artifact(name):
        path = ROOT / "contracts" / "artifacts" / "src" / f"{name}.sol" / f"{name}.json"
        return json.loads(path.read_text())

    def receipt(tx_hash):
        result = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=30)
        if result.status != 1:
            raise RuntimeError("Anvil transaction reverted.")
        return result

    def deploy(name, *args):
        artifact = contract_artifact(name)
        contract = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
        return receipt(contract.constructor(*args).transact({"from": deployer})).contractAddress

    deployment = DEMO / "deployment.json"
    oracle_file = DEMO / "oracle.key"
    if deployment.exists():
        addresses = json.loads(deployment.read_text())
        oracle = Account.from_key(oracle_file.read_text().strip())
        if not all(w3.eth.get_code(addresses[key]) for key in ("token", "registry", "market")):
            raise SystemExit("The saved demo deployment is absent. Restart Anvil with its saved demo state.")
        if oracle.address != addresses["oracle"]:
            raise SystemExit("The local deployment and signer files do not match.")
    else:
        oracle = Account.create()
        oracle_file.write_text(oracle.key.hex())
        token = deploy("MockUSDC")
        registry = deploy("AgentRegistry")
        market = deploy("AgentMarketplace", token, dao, staker, oracle.address)
        addresses = {"token": token, "registry": registry, "market": market, "oracle": oracle.address,
                     "start_block": w3.eth.block_number}
        deployment.write_text(json.dumps(addresses, indent=2))

    for account in (oracle.address, buyer):
        if w3.eth.get_balance(account) < w3.to_wei("0.1", "ether"):
            receipt(w3.eth.send_transaction({"from": deployer, "to": account, "value": w3.to_wei(1, "ether")}))
    token = w3.eth.contract(address=addresses["token"], abi=contract_artifact("MockUSDC")["abi"])
    if token.functions.balanceOf(buyer).call() < 10_000_000:
        receipt(token.functions.transfer(buyer, 100_000_000).transact({"from": deployer}))
    market = w3.eth.contract(address=addresses["market"], abi=contract_artifact("AgentMarketplace")["abi"])
    return w3, receipt, market, addresses, oracle.key.hex(), seller, buyer


async def publish_demo_agent(w3, receipt, market, seller):
    from sqlalchemy import select
    from backend.db.models import Agent, AgentVersion, AuditLog, User, Wallet, utc_now
    from backend.db.session import async_session_factory, init_db

    await init_db()
    async with async_session_factory() as session:
        existing = await session.scalar(select(Agent).where(Agent.slug == SLUG))
        if existing:
            return existing.id
        owner = User(full_name="AgentChain Local Demo Publisher", is_verified=True)
        session.add(owner)
        await session.flush()
        session.add(Wallet(user_id=owner.id, address=seller.lower(), chain_id=31337, is_primary=True, is_verified=True))
        agent = Agent(owner_id=owner.id, name="Local Research Brief", slug=SLUG, category="research",
                      description="Summarizes notes and supplied sources using a local AI model.",
                      tags=["local", "research"], status="DRAFT", price_per_call_usdc=0.05)
        session.add(agent)
        await session.flush()
        version = AgentVersion(agent_id=agent.id, version="v1.0.0", model_provider="local",
                               model_name=MODEL, temperature=0.2, max_tokens=384,
                               system_instructions="Turn the material provided by the user into a short research brief. "
                                                   "Use 3 to 5 bullets. State which details are still unknown. "
                                                   "For general questions, answer concisely and label assumptions.")
        session.add(version)
        await session.flush()
        agent_bytes = agent.id.replace("-", "").encode("ascii")
        version_hash = Web3.to_hex(Web3.keccak(text=version.system_instructions))
        registration = await asyncio.to_thread(
            lambda: receipt(market.functions.registerAgent(agent_bytes, version_hash, seller).transact({"from": seller}))
        )
        assert market.functions.registeredAgents(agent_bytes).call()[2] == seller
        agent.current_version_id = version.id
        agent.status = "PUBLISHED"
        agent.published_at = utc_now()
        version.onchain_tx_hash = Web3.to_hex(registration.transactionHash)
        version.onchain_block_number = registration.blockNumber
        session.add(AuditLog(actor_id=owner.id, action="AGENT_PUBLISHED", resource_type="agent", resource_id=agent.id))
        await session.commit()
        return agent.id


def main():
    argument_parser = argparse.ArgumentParser()
    argument_parser.add_argument("--buyer-wallet", help="Public wallet address to fund on local Anvil.")
    args = argument_parser.parse_args()
    os.umask(0o077)
    os.chdir(ROOT)
    DEMO.mkdir(mode=0o700, exist_ok=True)
    DEMO.chmod(0o700)
    database = DEMO / "demo.sqlite3"
    clone_database(ROOT / "agentchain.db", database)
    w3, receipt, market, addresses, oracle, seller, buyer = prepare_chain(args.buyer_wallet)

    backend = {
        "ENVIRONMENT": "development", "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
        "BACKEND_URL": "http://localhost:8001", "FRONTEND_URL": "http://localhost:3001",
        "OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": "", "GOOGLE_API_KEY": "",
        "OLLAMA_BASE_URL": "http://127.0.0.1:11434", "OLLAMA_MODEL": MODEL, "POLYGON_RPC_URL": RPC,
        "CHAIN_ID": 31337, "MARKETPLACE_CONTRACT_ADDRESS": addresses["market"],
        "REGISTRY_CONTRACT_ADDRESS": addresses["registry"], "BLOCKCHAIN_INDEXER_ENABLED": "true",
        "SETTLEMENT_ORACLE_PRIVATE_KEY": oracle, "INDEXER_START_BLOCK": addresses["start_block"],
        "CONFIRMATION_DEPTH": 2, "INDEXER_POLL_INTERVAL_SECONDS": 1,
    }
    frontend = {
        "NEXT_PUBLIC_DEMO_MODEL": MODEL, "NEXT_PUBLIC_LOCAL_RPC_URL": RPC, "NEXT_PUBLIC_CHAIN_ID": 31337,
        "NEXT_PUBLIC_AGENT_MARKETPLACE_ADDRESS": addresses["market"],
        "NEXT_PUBLIC_REGISTRY_CONTRACT_ADDRESS": addresses["registry"],
        "NEXT_PUBLIC_USDC_CONTRACT_ADDRESS": addresses["token"],
        "NEXT_PUBLIC_WALLETCONNECT_PROJECT_ID": "", "NEXT_PUBLIC_API_URL": "http://localhost:8001",
    }
    write_environment(DEMO / "backend.env", backend)
    write_environment(DEMO / "frontend.env", frontend)
    os.environ.update({key: str(value) for key, value in backend.items()})
    agent_id = asyncio.run(publish_demo_agent(w3, receipt, market, seller))
    print(f"Demo agent: http://localhost:3001/agents/{agent_id}")
    print(f"Test buyer: {buyer}. Chain ID: 31337. RPC: {RPC}. Test USDC: {addresses['token']}.")


if __name__ == "__main__":
    main()

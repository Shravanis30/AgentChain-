"""Exercise the running AgentChain demo with a fresh buyer and real local receipts."""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

API = "http://127.0.0.1:8001/api/v1"
RPC = "http://127.0.0.1:18546"


def read_contract(w3, name, address):
    path = Path("contracts/artifacts/src") / f"{name}.sol" / f"{name}.json"
    return w3.eth.contract(address=address, abi=json.loads(path.read_text())["abi"])


def main():
    deployment = json.loads(Path(".env.demo-runtime/deployment.json").read_text())
    w3 = Web3(Web3.HTTPProvider(RPC, request_kwargs={"timeout": 15}))
    assert w3.eth.chain_id == 31337
    token = read_contract(w3, "MockUSDC", deployment["token"])
    market = read_contract(w3, "AgentMarketplace", deployment["market"])
    funder = w3.eth.accounts[0]
    buyer = Account.create()

    def receipt(tx_hash):
        tx_receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=45)
        assert tx_receipt.status == 1, Web3.to_hex(tx_hash)
        return tx_receipt

    def sign_contract_call(call):
        tx = call.build_transaction({
            "from": buyer.address, "chainId": 31337,
            "nonce": w3.eth.get_transaction_count(buyer.address), "gasPrice": w3.eth.gas_price,
        })
        raw = buyer.sign_transaction(tx).raw_transaction
        return receipt(w3.eth.send_raw_transaction(raw))

    with httpx.Client(base_url=API, timeout=20, trust_env=False) as api:
        def request(method, path, **kwargs):
            response = api.request(method, path, **kwargs)
            assert response.is_success, (response.status_code, response.json().get("detail"))
            return response.json()

        nonce = request("GET", "/auth/nonce", params={"wallet_address": buyer.address})["nonce"]
        message = (
            f"localhost:3001 wants you to sign in with your Ethereum account:\n{buyer.address}\n\n"
            "Verify the local AgentChain demo.\n\nURI: http://localhost:3001\nVersion: 1\n"
            f"Chain ID: 31337\nNonce: {nonce}\nIssued At: {datetime.now(timezone.utc).isoformat()}"
        )
        signature = Web3.to_hex(buyer.sign_message(encode_defunct(text=message)).signature)
        login = request("POST", "/auth/siwe", json={
            "wallet_address": buyer.address, "message": message, "signature": signature,
        })
        api.headers["Authorization"] = f"Bearer {login['access_token']}"
        assert request("GET", "/auth/me")["id"] == login["user_id"]
        print("PASS real SIWE login on local chain", flush=True)

        agents = request("GET", "/marketplace/agents", params={"category": "research"})["agents"]
        agent = next(item for item in agents if item["slug"] == "local-research-brief")
        detail = request("GET", f"/marketplace/agents/{agent['id']}")
        version_id = detail["current_version_id"]
        registration = market.functions.registeredAgents(agent["id"].replace("-", "").encode()).call()
        assert registration[4] is True
        print("PASS marketplace listing and matching on-chain registration", flush=True)
        payload = {
            "title": "Local demo verification",
            "user_prompt": "Prepare a brief from these facts: AgentChain uses local models, contracts lock test tokens, and the indexer observes two confirmations.",
            "agent_version_id": version_id, "workflow_mode": "single",
        }

        def await_task(task_id, paid=False):
            for _ in range(110):
                task = request("GET", f"/tasks/{task_id}")
                assert task["status"] not in {"FAILED", "CANCELLED", "TIMED_OUT"}, task["error_message"]
                if task["status"] == "COMPLETED" and (not paid or task["escrow"]["status"] == "SETTLED"):
                    assert task["final_output"].strip() and task["proof_of_task_hash"]
                    return task
                time.sleep(1)
            raise AssertionError(f"Timed out waiting for task {task_id}")

        ordinary = request("POST", "/tasks/submit", json=payload)
        ordinary_task = await_task(ordinary["task_id"])
        assert ordinary_task["escrow"] is None and ordinary_task["steps"][0]["tokens_used"] > 0
        print("PASS real local model generation and persisted task proof", ordinary["task_id"], flush=True)

        receipt(w3.eth.send_transaction({"from": funder, "to": buyer.address, "value": w3.to_wei(1, "ether")}))
        receipt(token.functions.transfer(buyer.address, 1_000_000).transact({"from": funder}))
        paid = request("POST", "/tasks/submit", json={
            **payload, "budget_usdc": 0.05, "escrow_client_wallet": buyer.address,
        })
        escrow = paid["escrow"]
        assert escrow["chain_id"] == 31337 and escrow["status"] == "CREATED"
        before_funding = request("GET", f"/tasks/{paid['task_id']}")
        assert before_funding["status"] == "QUEUED" and before_funding["escrow"]["deposit_tx_hash"] is None
        sign_contract_call(token.functions.approve(market.address, 50_000))
        payment = sign_contract_call(market.functions.lockTaskEscrow(
            escrow["identifier"], Web3.to_checksum_address(escrow["developer_wallet"]), 50_000, 3600,
        ))
        paid_task = await_task(paid["task_id"], paid=True)
        final = paid_task["escrow"]
        assert final["deposit_tx_hash"] == Web3.to_hex(payment.transactionHash)
        settlement = w3.eth.get_transaction_receipt(final["settlement_tx_hash"])
        assert settlement.status == 1 and settlement.blockNumber > payment.blockNumber
        displayed = request("GET", "/financial/escrows")
        assert any(row["settlement_tx_hash"] == final["settlement_tx_hash"] for row in displayed)
        print("PASS approval, funding, worker execution, confirmed settlement and wallet history", paid["task_id"], flush=True)
        print("Funding receipt:", final["deposit_tx_hash"], flush=True)
        print("Settlement receipt:", final["settlement_tx_hash"], flush=True)


if __name__ == "__main__":
    main()

from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import or_, select

from backend.db.session import get_db
from backend.db.models import AuditLog, Escrow, Task, User, LedgerAccount, LedgerEntry, Withdrawal
from backend.auth_service.rbac import get_current_user, require_permission
from backend.financial.ledger import ledger_service
from backend.financial.withdrawals import withdrawal_service

router = APIRouter(prefix="/api/v1/financial", tags=["Financial Ledger & Earnings"])

class WithdrawalRequestSchema(BaseModel):
    destination_wallet: str
    amount_usdc: float = Field(..., gt=0.0)

@router.get("/summary")
async def get_financial_summary(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Returns developer earnings balance, buyer spending balance, ledger entries, and withdrawals."""
    balance = await ledger_service.get_user_balance(session, user.id)
    spending_balance = await ledger_service.get_buyer_balance(session, user.id)
    withdrawals = await withdrawal_service.list_withdrawals(session, user.id)

    # Load recent ledger entries across both developer earnings and buyer wallet accounts
    dev_acc = await ledger_service.get_or_create_account(session, "DEVELOPER_EARNINGS", user_id=user.id)
    buyer_acc = await ledger_service.get_or_create_account(session, "USER_USDC_BALANCE", user_id=user.id)
    stmt = (
        select(LedgerEntry)
        .where(LedgerEntry.account_id.in_([dev_acc.id, buyer_acc.id]))
        .order_by(LedgerEntry.created_at.desc())
        .limit(30)
    )
    res = await session.execute(stmt)
    entries = res.scalars().all()

    return {
        "user_id": user.id,
        "available_balance_usdc": balance,
        "spending_balance_usdc": spending_balance,
        "currency": "USDC",
        "recent_entries": [
            {
                "id": e.id,
                "type": e.entry_type,
                "amount": float(e.amount),
                "balance_after": float(e.balance_after),
                "description": e.description,
                "created_at": e.created_at.isoformat()
            }
            for e in entries
        ],
        "withdrawals": withdrawals
    }


class DemoTopupSchema(BaseModel):
    amount_usdc: float = Field(default=25.0, gt=0.0, le=500.0)


@router.post("/topup")
async def topup_spending_balance(
    req: DemoTopupSchema,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Credits test USDC into user's spending wallet in non-production environments."""
    import uuid
    from backend.config import settings

    if settings.ENVIRONMENT.lower() == "production" and not settings.ALLOW_DEMO_TOPUP:
        raise HTTPException(status_code=403, detail="Demo wallet top-up is disabled in production.")

    res = await ledger_service.credit_buyer_balance(
        session=session,
        user_id=user.id,
        amount_usdc=req.amount_usdc,
        reference_id=f"topup:{user.id}:{uuid.uuid4().hex[:12]}",
        description=f"Test USDC deposit (+${req.amount_usdc:.2f} USDC)",
    )
    session.add(AuditLog(
        actor_id=user.id,
        action="BUYER_WALLET_TOPUP",
        resource_type="ledger",
        resource_id=user.id,
        details={"amount_usdc": req.amount_usdc, "balance_after": res["balance_usdc"]},
    ))
    await session.commit()
    return {"status": "success", "spending_balance_usdc": res["balance_usdc"], "credited_usdc": req.amount_usdc}

@router.get("/escrows")
async def list_escrow_history(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        select(Escrow, Task.title, Task.proof_of_task_hash).join(Task, Task.id == Escrow.task_id)
        .where(or_(Escrow.buyer_id == user.id, Escrow.agent_owner_id == user.id))
        .order_by(Escrow.created_at.desc(), Escrow.id).limit(100)
    )
    return [
        {"id": escrow.id, "task_id": escrow.task_id, "title": title,
         "role": "buyer" if escrow.buyer_id == user.id else "developer",
         "status": escrow.status, "chain_id": escrow.chain_id, "amount_usdc": float(escrow.amount_usdc),
         "escrow_identifier": escrow.escrow_identifier,
         "proof_of_task_hash": proof_of_task_hash,
         "deposit_tx_hash": escrow.deposit_tx_hash, "settlement_tx_hash": escrow.settlement_tx_hash,
         "refund_tx_hash": escrow.refund_tx_hash, "created_at": escrow.created_at.isoformat()}
        for escrow, title, proof_of_task_hash in result
    ]


class RaiseDisputeSchema(BaseModel):
    reason: str = Field(..., min_length=5, max_length=500)
    tx_hash: Optional[str] = Field(default=None, max_length=66)


@router.post("/escrows/{escrow_id}/dispute")
async def raise_escrow_dispute(
    escrow_id: str,
    req: RaiseDisputeSchema,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Allows buyer or agent developer to open an arbitration dispute on a funded/active escrow."""
    escrow = await session.get(Escrow, escrow_id)
    if not escrow:
        raise HTTPException(status_code=404, detail="Escrow not found.")
    if user.id not in {escrow.buyer_id, escrow.agent_owner_id}:
        raise HTTPException(status_code=403, detail="Only escrow participants can raise a dispute.")
    if escrow.status == "DISPUTED":
        return {"status": "success", "escrow_id": escrow.id, "new_status": escrow.status}
    if escrow.status in {"SETTLED", "REFUNDED", "CANCELLED"}:
        raise HTTPException(status_code=400, detail=f"Cannot dispute escrow in '{escrow.status}' state.")

    escrow.status = "DISPUTED"
    session.add(AuditLog(
        actor_id=user.id,
        action="ESCROW_DISPUTE_RAISED",
        resource_type="escrow",
        resource_id=escrow.id,
        details={"reason": req.reason, "tx_hash": req.tx_hash},
    ))
    await session.commit()
    return {"status": "success", "escrow_id": escrow.id, "new_status": escrow.status}


@router.post("/escrows/{escrow_id}/release")
async def release_locked_escrow_to_owner(
    escrow_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Allows the buyer who locked escrow funds to release/send payment directly to the agent owner."""
    from web3 import Web3
    from backend.db.models import utc_now

    escrow = await session.get(Escrow, escrow_id)
    if not escrow:
        raise HTTPException(status_code=404, detail="Escrow not found.")
    if user.id != escrow.buyer_id:
        raise HTTPException(status_code=403, detail="Only the buyer who funded this escrow can release payment to the owner.")
    if escrow.status == "SETTLED":
        return {
            "status": "success",
            "escrow_id": escrow.id,
            "new_status": escrow.status,
            "tx_hash": escrow.settlement_tx_hash,
        }
    if escrow.status in {"REFUNDED", "CANCELLED", "DISPUTED"}:
        raise HTTPException(status_code=400, detail=f"Cannot release escrow in '{escrow.status}' state.")

    task = await session.get(Task, escrow.task_id) if escrow.task_id else None
    proof_hash = (
        (task.proof_of_task_hash if task and task.proof_of_task_hash else None)
        or Web3.to_hex(Web3.keccak(text=f"buyer-release:{escrow.task_id}:{escrow.id}"))
    )

    onchain_tx_hash = None
    if escrow.escrow_identifier and escrow.deposit_tx_hash:
        try:
            from backend.blockchain.escrow_client import escrow_client
            from backend.blockchain.transaction_service import transaction_service

            oracle_acct = transaction_service.get_oracle_account()
            if oracle_acct is not None:
                onchain = await escrow_client.get_escrow_details(escrow.escrow_identifier)
                if onchain.get("status") == "SETTLED":
                    onchain_tx_hash = escrow.settlement_tx_hash
                elif onchain.get("status") == "LOCKED":
                    contract = escrow_client.get_escrow_contract()
                    onchain_oracle = (await contract.functions.settlementOracle().call()).lower()
                    onchain_owner = (await contract.functions.owner().call()).lower()
                    if oracle_acct.address.lower() not in {onchain_oracle, onchain_owner}:
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                f"Configured SETTLEMENT_ORACLE_PRIVATE_KEY ({oracle_acct.address}) is not authorized "
                                f"on marketplace contract {escrow_client.escrow_address} "
                                f"(expected {onchain_oracle} or owner {onchain_owner}). "
                                "Update SETTLEMENT_ORACLE_PRIVATE_KEY on Render to the g4 wallet key or call setSettlementOracle."
                            ),
                        )
                    onchain_tx_hash = await escrow_client.settle_task_escrow(
                        oracle_account=oracle_acct,
                        task_id=escrow.escrow_identifier,
                        proof_hash=proof_hash,
                    )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"On-chain settlement transfer failed: {exc}",
            ) from exc

    escrow.status = "SETTLED"
    escrow.settled_at = utc_now()
    if onchain_tx_hash:
        escrow.settlement_tx_hash = onchain_tx_hash

    await ledger_service.record_task_settlement(
        session=session,
        task_id=escrow.task_id,
        developer_id=escrow.agent_owner_id or "dev-system",
        gross_amount_usdc=escrow.amount_usdc,
        proof_hash=proof_hash,
        agent_id=None,
    )
    session.add(AuditLog(
        actor_id=user.id,
        action="ESCROW_RELEASED_BY_BUYER",
        resource_type="escrow",
        resource_id=escrow.id,
        details={"new_status": "SETTLED", "tx_hash": onchain_tx_hash, "proof_hash": proof_hash},
    ))
    await session.commit()
    return {
        "status": "success",
        "escrow_id": escrow.id,
        "new_status": escrow.status,
        "tx_hash": onchain_tx_hash,
        "proof_hash": proof_hash,
    }


@router.post("/withdraw", dependencies=[Depends(require_permission("withdrawal:create"))])
async def request_developer_withdrawal(
    req: WithdrawalRequestSchema,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Initiates a non-custodial withdrawal request from developer earnings balance."""
    return await withdrawal_service.request_withdrawal(
        session=session,
        user=user,
        destination_wallet=req.destination_wallet,
        amount_usdc=req.amount_usdc
    )

@router.get("/withdrawals")
async def list_withdrawals(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    return await withdrawal_service.list_withdrawals(session, user.id)

class FaucetRequestSchema(BaseModel):
    wallet_address: str

@router.post("/faucet")
async def claim_testnet_faucet(
    req: FaucetRequestSchema,
    user: User = Depends(get_current_user),
):
    """Dispenses 0.02 testnet POL from the platform deployer wallet to the user's wallet address."""
    from web3 import Web3
    from eth_account import Account
    from backend.config import settings

    deployer_key = settings.DEPLOYER_PRIVATE_KEY
    if not deployer_key:
        raise HTTPException(status_code=500, detail="Platform deployer key not configured.")

    rpc_url = settings.POLYGON_RPC_URL or "https://polygon-amoy-bor-rpc.publicnode.com"
    w3 = Web3(Web3.HTTPProvider(rpc_url))
    if not w3.is_connected():
        raise HTTPException(status_code=503, detail="Unable to connect to Polygon Amoy RPC.")

    try:
        acct = Account.from_key(deployer_key)
        target = Web3.to_checksum_address(req.wallet_address)
        balance = w3.eth.get_balance(acct.address)
        amount_wei = w3.to_wei(0.02, 'ether')

        gas_price = w3.eth.gas_price
        gas_limit = 21000
        if balance < (amount_wei + gas_price * gas_limit):
            raise HTTPException(status_code=400, detail="Faucet reserve temporarily exhausted.")

        tx = {
            'nonce': w3.eth.get_transaction_count(acct.address),
            'to': target,
            'value': amount_wei,
            'gas': gas_limit,
            'gasPrice': gas_price,
            'chainId': settings.CHAIN_ID or 80002
        }
        signed = acct.sign_transaction(tx)
        tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
        hex_hash = tx_hash.hex()
        if not hex_hash.startswith("0x"):
            hex_hash = f"0x{hex_hash}"

        return {
            "success": True,
            "amount_pol": 0.02,
            "recipient": target,
            "tx_hash": hex_hash,
            "explorer_url": f"https://amoy.polygonscan.com/tx/{hex_hash}"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Faucet transfer failed: {str(e)}")

from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from backend.db.session import get_db
from backend.db.models import (
    User,
    Agent,
    AuditLog,
    SecurityEvent,
    WorkspaceContainer,
    WorkspaceLease,
    Task,
    Escrow,
    utc_now,
)
from backend.auth_service.rbac import get_current_user, require_permission

router = APIRouter(prefix="/api/v1/admin", tags=["Admin & Platform Governance"])

class AdminRejectSchema(BaseModel):
    reason: Optional[str] = "Admin rejection during moderation"

class AdminUserStatusUpdate(BaseModel):
    is_active: bool

class AdminUserProfileUpdate(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=100)

@router.get("/users", dependencies=[Depends(require_permission("admin:users"))])
async def list_all_users(session: AsyncSession = Depends(get_db)):
    stmt = select(User).order_by(User.created_at.desc()).limit(100)
    res = await session.execute(stmt)
    users = res.unique().scalars().all()
    results = []
    for u in users:
        roles = [ur.role.name for ur in u.user_roles if ur.role]
        if not roles:
            roles = ["USER"]
        
        primary_wallet = None
        for w in u.wallets:
            if w.is_primary:
                primary_wallet = w.address
                break
        if not primary_wallet and u.wallets:
            primary_wallet = u.wallets[0].address

        display_email = u.email
        if not display_email and primary_wallet:
            display_email = f"{primary_wallet[:6]}...{primary_wallet[-4:]}"
        elif not display_email:
            display_email = "No Email"

        if "SUPER_ADMIN" in roles:
            primary_role = "SUPER_ADMIN"
        elif "ADMIN" in roles:
            primary_role = "ADMIN"
        elif "AGENT_OWNER" in roles:
            primary_role = "AGENT_OWNER"
        else:
            primary_role = roles[0]

        results.append({
            "id": u.id,
            "email": display_email,
            "raw_email": u.email,
            "full_name": u.full_name,
            "is_active": u.is_active,
            "roles": roles,
            "primary_role": primary_role,
            "primary_wallet": primary_wallet,
            "wallets": [w.address for w in u.wallets],
            "wallets_count": len(u.wallets),
            "created_at": u.created_at.isoformat()
        })
    return results

@router.post("/users/{user_id}/status", dependencies=[Depends(require_permission("admin:users"))])
async def update_user_status(
    user_id: str,
    payload: AdminUserStatusUpdate,
    admin_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Updates user active status (suspend / reactivate), preventing self-suspension."""
    if admin_user.id == user_id and not payload.is_active:
        raise HTTPException(status_code=400, detail="Administrators cannot suspend their own account.")

    stmt = select(User).where(User.id == user_id)
    res = await session.execute(stmt)
    target_user = res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found.")

    target_user.is_active = payload.is_active
    audit = AuditLog(
        actor_id=admin_user.id,
        action="USER_SUSPENDED_BY_ADMIN" if not payload.is_active else "USER_REACTIVATED_BY_ADMIN",
        resource_type="user",
        resource_id=target_user.id,
        details={"new_is_active": payload.is_active}
    )
    session.add(audit)
    await session.commit()
    await session.refresh(target_user)

    return {
        "status": "success",
        "user_id": target_user.id,
        "is_active": target_user.is_active
    }

@router.patch("/users/{user_id}", dependencies=[Depends(require_permission("admin:users"))])
async def update_user_profile_by_admin(
    user_id: str,
    payload: AdminUserProfileUpdate,
    admin_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Updates a user's display name cleanly from Admin User Management."""
    target_user = await session.get(User, user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found.")

    clean_name = payload.full_name.strip()
    target_user.full_name = clean_name
    session.add(AuditLog(
        actor_id=admin_user.id,
        action="USER_RENAMED_BY_ADMIN",
        resource_type="user",
        resource_id=target_user.id,
        details={"full_name": clean_name},
    ))
    await session.commit()
    return {"status": "success", "user_id": target_user.id, "full_name": target_user.full_name}

@router.get("/agents/pending", dependencies=[Depends(require_permission("admin:agents"))])
async def list_pending_agents(session: AsyncSession = Depends(get_db)):
    """Lists agents waiting for administrative review."""
    stmt = select(Agent).where(Agent.status.in_(["PENDING_REVIEW", "VALIDATED"])).order_by(Agent.updated_at.asc())
    res = await session.execute(stmt)
    agents = res.scalars().all()
    results = []
    for a in agents:
        owner_wallet = None
        if a.owner and a.owner.wallets:
            for w in a.owner.wallets:
                if w.is_primary:
                    owner_wallet = w.address
                    break
            if not owner_wallet and a.owner.wallets:
                owner_wallet = a.owner.wallets[0].address

        owner_name = (a.owner.full_name if a.owner and a.owner.full_name else None) or (
            f"{owner_wallet[:6]}...{owner_wallet[-4:]}" if owner_wallet else a.owner_id
        )

        results.append({
            "id": a.id,
            "name": a.name,
            "slug": a.slug,
            "description": a.description,
            "category": a.category,
            "status": a.status,
            "owner_id": a.owner_id,
            "owner_name": owner_name,
            "owner_wallet": owner_wallet,
            "price_per_call_usdc": float(a.price_per_call_usdc or 0),
            "pricing_model": a.pricing_model,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "latest_version": a.versions[-1].version if a.versions else "v1.0.0",
            "last_validation": a.validations[-1].passed if a.validations else False
        })
    return results

@router.post("/agents/{agent_id}/approve", dependencies=[Depends(require_permission("admin:agents"))])
async def approve_agent(
    agent_id: str,
    admin_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Approves an agent submission (enforces that owner cannot self-approve)."""
    stmt = select(Agent).where(Agent.id == agent_id)
    res = await session.execute(stmt)
    agent = res.scalar_one_or_none()

    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found.")

    if agent.owner_id == admin_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Conflict of interest: Agent owners cannot approve their own agents."
        )

    if agent.status not in ["PENDING_REVIEW", "VALIDATED"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Agent is not in reviewable state (current: '{agent.status}')."
        )

    agent.status = "APPROVED"
    audit = AuditLog(
        actor_id=admin_user.id,
        action="AGENT_APPROVED_BY_ADMIN",
        resource_type="agent",
        resource_id=agent.id,
        details={"owner_id": agent.owner_id}
    )
    session.add(audit)
    await session.commit()

    return {"status": "success", "agent_id": agent.id, "new_status": agent.status}

@router.post("/agents/{agent_id}/reject", dependencies=[Depends(require_permission("admin:agents"))])
async def reject_agent(
    agent_id: str,
    req: Optional[AdminRejectSchema] = None,
    admin_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Rejects an agent submission with feedback reason."""
    stmt = select(Agent).where(Agent.id == agent_id)
    res = await session.execute(stmt)
    agent = res.scalar_one_or_none()

    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found.")

    agent.status = "REJECTED"
    reason = req.reason if req and req.reason else "Admin rejection during moderation"
    audit = AuditLog(
        actor_id=admin_user.id,
        action="AGENT_REJECTED_BY_ADMIN",
        resource_type="agent",
        resource_id=agent.id,
        details={"reason": reason}
    )
    session.add(audit)
    await session.commit()

    return {"status": "success", "agent_id": agent.id, "new_status": agent.status, "reason": reason}

@router.post("/agents/{agent_id}/suspend", dependencies=[Depends(require_permission("admin:agents"))])
async def suspend_agent(
    agent_id: str,
    admin_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Immediately suspends an agent, removing it from the public marketplace."""
    stmt = select(Agent).where(Agent.id == agent_id)
    res = await session.execute(stmt)
    agent = res.scalar_one_or_none()

    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found.")

    agent.status = "SUSPENDED"
    agent.suspended_at = utc_now()

    audit = AuditLog(
        actor_id=admin_user.id,
        action="AGENT_SUSPENDED_BY_ADMIN",
        resource_type="agent",
        resource_id=agent.id
    )
    session.add(audit)
    await session.commit()

    return {"status": "success", "agent_id": agent.id, "new_status": agent.status}

@router.get("/audit-logs", dependencies=[Depends(require_permission("admin:audit"))])
async def list_audit_logs(session: AsyncSession = Depends(get_db)):
    stmt = select(AuditLog).order_by(AuditLog.timestamp.desc()).limit(100)
    res = await session.execute(stmt)
    logs = res.scalars().all()
    return [
        {
            "id": l.id,
            "actor_id": l.actor_id,
            "action": l.action,
            "resource_type": l.resource_type,
            "resource_id": l.resource_id,
            "details": l.details,
            "timestamp": l.timestamp.isoformat()
        }
        for l in logs
    ]

@router.get("/security-events", dependencies=[Depends(require_permission("admin:security"))])
async def list_security_events(session: AsyncSession = Depends(get_db)):
    stmt = select(SecurityEvent).order_by(SecurityEvent.timestamp.desc()).limit(100)
    res = await session.execute(stmt)
    events = res.scalars().all()
    return [
        {
            "id": e.id,
            "event_type": e.event_type,
            "severity": e.severity,
            "actor_id": e.actor_id,
            "payload": e.raw_payload,
            "mitigated": e.mitigated,
            "timestamp": e.timestamp.isoformat()
        }
        for e in events
    ]

@router.get("/stats", dependencies=[Depends(require_permission("admin:users"))])
async def get_admin_overview_stats(session: AsyncSession = Depends(get_db)):
    """Aggregates real production metrics from PostgreSQL database."""
    # 1. Agents Breakdown
    total_agents = await session.scalar(select(func.count(Agent.id))) or 0
    published_agents = await session.scalar(
        select(func.count(Agent.id)).where(Agent.status == "PUBLISHED")
    ) or 0
    pending_agents = await session.scalar(
        select(func.count(Agent.id)).where(Agent.status.in_(["PENDING_REVIEW", "VALIDATED"]))
    ) or 0

    # 2. Workspaces Breakdown
    total_workspaces = await session.scalar(select(func.count(WorkspaceContainer.id))) or 0
    running_workspaces = await session.scalar(
        select(func.count(WorkspaceContainer.id)).where(WorkspaceContainer.status == "RUNNING")
    ) or 0
    stopped_workspaces = total_workspaces - running_workspaces

    # 3. Task Escrow GMV (from funded/settled escrows)
    task_gmv = await session.scalar(
        select(func.sum(Escrow.amount_usdc)).where(
            Escrow.status.in_(["FUNDED", "SETTLEMENT_PENDING", "SETTLED"])
        )
    ) or 0.0
    task_gmv = float(task_gmv)

    # 4. Workspace Rental GMV
    lease_gmv = await session.scalar(select(func.sum(WorkspaceLease.gross_amount_usdc))) or 0.0
    lease_gmv = float(lease_gmv)

    # 5. Escrow Distributions (85% Developer / 10% Stakers / 5% DAO Pool)
    settled_gmv = await session.scalar(
        select(func.sum(Escrow.amount_usdc)).where(Escrow.status == "SETTLED")
    ) or 0.0
    total_settled_volume = float(settled_gmv) + lease_gmv
    dev_payouts = round(total_settled_volume * 0.85, 4)
    staker_rewards = round(total_settled_volume * 0.10, 4)
    dao_vault = round(total_settled_volume * 0.05, 4)
    treasury_fees = round(staker_rewards + dao_vault, 4)

    return {
        "total_agents": total_agents,
        "published_agents": published_agents,
        "pending_agents": pending_agents,
        "total_workspaces": total_workspaces,
        "running_workspaces": running_workspaces,
        "stopped_workspaces": stopped_workspaces,
        "task_escrow_gmv_usdc": task_gmv,
        "workspace_rental_gmv_usdc": lease_gmv,
        "treasury_fees_usdc": treasury_fees,
        "dev_distributions_usdc": dev_payouts,
        "staker_distributions_usdc": staker_rewards,
        "dao_distributions_usdc": dao_vault
    }

@router.get("/workspaces", dependencies=[Depends(require_permission("admin:users"))])
async def list_admin_workspaces(session: AsyncSession = Depends(get_db)):
    """Lists real global workspace containers from database for administrative monitoring."""
    from backend.workspaces.poller import refresh_workspace_telemetry

    stmt = (
        select(WorkspaceContainer)
        .options(selectinload(WorkspaceContainer.owner).selectinload(User.wallets))
        .order_by(WorkspaceContainer.created_at.desc())
        .limit(100)
    )
    res = await session.execute(stmt)
    workspaces = list(res.scalars().all())
    await refresh_workspace_telemetry(session, workspaces)
    await session.commit()

    results = []
    for w in workspaces:
        agent_name = w.agent.name if w.agent else f"Workspace {w.id[:8]}"
        if w.owner and w.owner.email:
            tenant_email = w.owner.email
        elif w.owner and w.owner.full_name:
            tenant_email = w.owner.full_name
        elif w.owner and getattr(w.owner, "wallets", None):
            tenant_email = w.owner.wallets[0].address
        else:
            tenant_email = "SIWE Tenant"
        uptime_hours = round(w.uptime_seconds / 3600, 1)

        results.append({
            "id": w.id,
            "agentName": agent_name,
            "tenantEmail": tenant_email,
            "cpuPercent": float(w.cpu_usage_percent),
            "ramMB": w.ram_usage_mb,
            "uptimeHours": uptime_hours,
            "status": w.status,
            "dockerContainerId": w.docker_container_id,
            "createdAt": w.created_at.isoformat()
        })
    return results

@router.post("/workspaces/{workspace_id}/flag", dependencies=[Depends(require_permission("admin:users"))])
async def flag_admin_workspace(
    workspace_id: str,
    admin_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Flags a workspace container for security review."""
    ws = await session.get(WorkspaceContainer, workspace_id)
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace container not found.")
    ws.status = "FLAGGED"
    session.add(AuditLog(
        actor_id=admin_user.id,
        action="WORKSPACE_FLAGGED_BY_ADMIN",
        resource_type="workspace",
        resource_id=ws.id,
    ))
    await session.commit()
    return {"status": "success", "workspace_id": ws.id, "new_status": ws.status}

@router.get("/revenue", dependencies=[Depends(require_permission("admin:users"))])
async def list_admin_revenue_ledger(session: AsyncSession = Depends(get_db)):
    """Lists real task escrow settlements and workspace lease ledger records from database."""
    results = []

    escrows = (
        await session.execute(
            select(Escrow)
            .where(Escrow.status == "SETTLED")
            .order_by(Escrow.settled_at.desc().nullslast(), Escrow.created_at.desc())
            .limit(100)
        )
    ).scalars().all()

    for e in escrows:
        buyer = await session.get(User, e.buyer_id) if e.buyer_id else None
        buyer_label = (buyer.email if buyer and buyer.email else None) or (
            f"{e.client_wallet[:6]}...{e.client_wallet[-4:]}" if e.client_wallet else f"buyer_{e.buyer_id[:8]}"
        )
        owner_addr = (
            f"{e.developer_wallet[:6]}...{e.developer_wallet[-4:]}" if e.developer_wallet else "Agent Developer"
        )
        gross = float(e.amount_usdc)
        fee_10 = round(gross * 0.10, 6)
        dao_5 = round(gross * 0.05, 6)
        payout_85 = round(gross - fee_10 - dao_5, 6)
        ts = e.settled_at or e.created_at
        results.append({
            "id": f"ESCROW-{e.id[:8].upper()}",
            "workspaceId": f"task-{e.task_id[:8]}",
            "renterEmail": buyer_label,
            "ownerAddress": owner_addr,
            "grossRentalUSDC": gross,
            "treasuryFee2USDC": fee_10,
            "daoFee5USDC": dao_5,
            "netPayoutUSDC": payout_85,
            "status": e.status,
            "date": ts.strftime("%Y-%m-%d") if ts else "",
            "txHash": e.settlement_tx_hash or e.deposit_tx_hash or "onchain-escrow",
        })

    stmt = select(WorkspaceLease).order_by(WorkspaceLease.created_at.desc()).limit(100)
    res = await session.execute(stmt)
    leases = res.scalars().all()

    for l in leases:
        ws_stmt = select(WorkspaceContainer).where(WorkspaceContainer.id == l.workspace_id)
        ws_res = await session.execute(ws_stmt)
        ws = ws_res.scalar_one_or_none()

        renter_stmt = select(User).where(User.id == l.renter_id)
        renter_res = await session.execute(renter_stmt)
        renter = renter_res.scalar_one_or_none()

        owner = None
        if ws:
            owner_stmt = select(User).where(User.id == ws.owner_id)
            owner_res = await session.execute(owner_stmt)
            owner = owner_res.scalar_one_or_none()

        renter_email = renter.email if renter and renter.email else f"renter_{l.renter_id[:8]}"
        owner_address = "Platform Treasury"
        if owner:
            owner_address = owner.email or f"user_{owner.id[:8]}"
            if owner.wallets:
                owner_address = f"{owner.wallets[0].address[:6]}...{owner.wallets[0].address[-4:]}"

        gross = float(l.gross_amount_usdc)
        fee_10 = round(gross * 0.10, 4)
        dao_5 = round(gross * 0.05, 4)
        payout_85 = round(gross * 0.85, 4)

        results.append({
            "id": f"LEDGER-{l.id[:8].upper()}",
            "workspaceId": f"ws-{l.workspace_id[:8]}",
            "renterEmail": renter_email,
            "ownerAddress": owner_address,
            "grossRentalUSDC": gross,
            "treasuryFee2USDC": fee_10,
            "daoFee5USDC": dao_5,
            "netPayoutUSDC": payout_85,
            "status": l.status,
            "date": l.created_at.strftime("%Y-%m-%d") if l.created_at else "",
            "txHash": l.tx_hash or "offchain-escrow"
        })
    results.sort(key=lambda row: row["date"], reverse=True)
    return results

class ResolveDisputeSchema(BaseModel):
    action: str  # "REFUND_BUYER" or "RELEASE_TO_OWNER"

@router.get("/disputes", dependencies=[Depends(require_permission("admin:users"))])
async def list_admin_disputes(session: AsyncSession = Depends(get_db)):
    """Lists arbitration dispute records from database (active and resolved escrow disputes)."""
    escrows = (
        await session.execute(
            select(Escrow)
            .where(Escrow.status.in_(["DISPUTED"]))
            .order_by(Escrow.created_at.desc())
            .limit(100)
        )
    ).scalars().all()
    results = []
    for e in escrows:
        buyer = await session.get(User, e.buyer_id) if e.buyer_id else None
        task = await session.get(Task, e.task_id) if e.task_id else None
        buyer_label = (buyer.email if buyer and buyer.email else None) or (
            f"{e.client_wallet[:6]}...{e.client_wallet[-4:]}" if e.client_wallet else f"buyer_{e.buyer_id[:8]}"
        )
        results.append({
            "id": e.id,
            "workspaceId": f"task-{e.task_id[:8]}",
            "renterEmail": buyer_label,
            "issue": f"Escrow dispute on '{task.title if task else e.task_id}'",
            "amountUSDC": float(e.amount_usdc),
            "status": "OPEN" if e.status == "DISPUTED" else "RESOLVED",
            "date": e.created_at.strftime("%Y-%m-%d") if e.created_at else "",
        })
    return results

@router.post("/disputes/{escrow_id}/resolve", dependencies=[Depends(require_permission("admin:disputes"))])
async def resolve_admin_dispute(
    escrow_id: str,
    req: ResolveDisputeSchema,
    admin_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Arbitrates an open escrow dispute."""
    escrow = await session.get(Escrow, escrow_id)
    if not escrow:
        raise HTTPException(status_code=404, detail="Disputed escrow not found.")
    if escrow.status != "DISPUTED":
        raise HTTPException(status_code=400, detail=f"Escrow is in '{escrow.status}' state, not DISPUTED.")
    if req.action not in {"REFUND_BUYER", "RELEASE_TO_OWNER"}:
        raise HTTPException(status_code=400, detail="Action must be REFUND_BUYER or RELEASE_TO_OWNER.")

    refund_client = req.action == "REFUND_BUYER"
    onchain_tx_hash = None
    if escrow.escrow_identifier and escrow.deposit_tx_hash:
        try:
            from eth_account import Account
            from backend.config import settings
            from backend.blockchain.escrow_client import escrow_client
            from backend.blockchain.transaction_service import transaction_service

            signer = (
                Account.from_key(settings.DEPLOYER_PRIVATE_KEY)
                if getattr(settings, "DEPLOYER_PRIVATE_KEY", None)
                else transaction_service.get_oracle_account()
            )
            if signer is not None:
                onchain = await escrow_client.get_escrow_details(escrow.escrow_identifier)
                if onchain.get("status") == "DISPUTED":
                    onchain_tx_hash = await escrow_client.resolve_dispute_onchain(
                        owner_account=signer,
                        task_id=escrow.escrow_identifier,
                        refund_client=refund_client,
                    )
        except Exception:
            # Allow administrative DB resolution even if RPC/contract owner key is unavailable locally
            onchain_tx_hash = None

    escrow.status = "REFUNDED" if refund_client else "SETTLED"
    if refund_client:
        escrow.refunded_at = utc_now()
        if onchain_tx_hash:
            escrow.refund_tx_hash = onchain_tx_hash
    else:
        escrow.settled_at = utc_now()
        if onchain_tx_hash:
            escrow.settlement_tx_hash = onchain_tx_hash
        from backend.financial.ledger import ledger_service
        await ledger_service.record_task_settlement(
            session=session,
            task_id=escrow.task_id,
            developer_id=escrow.agent_owner_id or "dev-system",
            gross_amount_usdc=escrow.amount_usdc,
            proof_hash=escrow.escrow_identifier or "admin-resolved",
            agent_id=None,
        )
    session.add(AuditLog(
        actor_id=admin_user.id,
        action="DISPUTE_RESOLVED_BY_ADMIN",
        resource_type="escrow",
        resource_id=escrow.id,
        details={"action": req.action, "new_status": escrow.status, "tx_hash": onchain_tx_hash},
    ))
    await session.commit()
    return {"status": "success", "escrow_id": escrow.id, "new_status": escrow.status, "tx_hash": onchain_tx_hash}


@router.get("/agents", dependencies=[Depends(require_permission("admin:agents"))])
async def list_all_admin_agents(session: AsyncSession = Depends(get_db)):
    """Lists all non-archived agents for full admin governance and cleanup."""
    stmt = select(Agent).order_by(Agent.created_at.desc()).limit(100)
    res = await session.execute(stmt)
    agents = res.scalars().all()
    results = []
    for a in agents:
        owner_wallet = None
        if a.owner and a.owner.wallets:
            for w in a.owner.wallets:
                if w.is_primary:
                    owner_wallet = w.address
                    break
            if not owner_wallet:
                owner_wallet = a.owner.wallets[0].address
        owner_name = (a.owner.full_name if a.owner and a.owner.full_name else None) or (
            f"{owner_wallet[:6]}...{owner_wallet[-4:]}" if owner_wallet else a.owner_id
        )
        results.append({
            "id": a.id,
            "name": a.name,
            "slug": a.slug,
            "category": a.category,
            "status": a.status,
            "owner_id": a.owner_id,
            "owner_name": owner_name,
            "owner_wallet": owner_wallet,
            "price_per_call_usdc": float(a.price_per_call_usdc or 0),
            "pricing_model": a.pricing_model,
            "latest_version": a.versions[-1].version if a.versions else "v1.0.0",
            "created_at": a.created_at.isoformat() if a.created_at else None,
        })
    return results


@router.delete("/agents/{agent_id}", dependencies=[Depends(require_permission("admin:agents"))])
async def delete_agent_by_admin(
    agent_id: str,
    admin_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Removes a test, duplicate, or policy-violating agent record cleanly."""
    agent = await session.get(Agent, agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found.")
    agent_name = agent.name

    # Delete linked workspace containers and leases cleanly first
    containers = (
        await session.execute(select(WorkspaceContainer).where(WorkspaceContainer.agent_id == agent_id))
    ).scalars().all()
    for ws in containers:
        leases = (
            await session.execute(select(WorkspaceLease).where(WorkspaceLease.workspace_id == ws.id))
        ).scalars().all()
        for lease in leases:
            await session.delete(lease)
        await session.delete(ws)

    await session.delete(agent)
    session.add(AuditLog(
        actor_id=admin_user.id,
        action="AGENT_DELETED_BY_ADMIN",
        resource_type="agent",
        resource_id=agent_id,
        details={"name": agent_name},
    ))
    await session.commit()
    return {"status": "success", "deleted_agent_id": agent_id}


@router.delete("/users/{user_id}", dependencies=[Depends(require_permission("admin:users"))])
async def delete_user_by_admin(
    user_id: str,
    admin_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Removes a non-admin fake/test user account cleanly from admin management."""
    if user_id == admin_user.id:
        raise HTTPException(status_code=400, detail="Administrators cannot delete their own account.")
    target = await session.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    target_roles = [ur.role.name for ur in target.user_roles if ur.role]
    if "SUPER_ADMIN" in target_roles:
        raise HTTPException(status_code=403, detail="Cannot delete SUPER_ADMIN accounts.")

    active_escrows = await session.scalar(
        select(func.count(Escrow.id)).where(
            (Escrow.buyer_id == user_id) | (Escrow.agent_owner_id == user_id),
            Escrow.status.in_(["FUNDED", "SETTLEMENT_PENDING", "DISPUTED"]),
        )
    ) or 0
    if active_escrows > 0:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete user with active/locked escrow contracts.",
        )

    # Remove agents owned by user and their workspace containers first
    owned_agents = (await session.execute(select(Agent).where(Agent.owner_id == user_id))).scalars().all()
    for ag in owned_agents:
        containers = (
            await session.execute(select(WorkspaceContainer).where(WorkspaceContainer.agent_id == ag.id))
        ).scalars().all()
        for ws in containers:
            leases = (
                await session.execute(select(WorkspaceLease).where(WorkspaceLease.workspace_id == ws.id))
            ).scalars().all()
            for lease in leases:
                await session.delete(lease)
            await session.delete(ws)
        await session.delete(ag)

    # Clear user's tasks & inactive escrows/workspaces
    user_tasks = (await session.execute(select(Task).where(Task.created_by == user_id))).scalars().all()
    for t in user_tasks:
        t_escrows = (await session.execute(select(Escrow).where(Escrow.task_id == t.id))).scalars().all()
        for esc in t_escrows:
            await session.delete(esc)
        await session.delete(t)

    other_escrows = (
        await session.execute(select(Escrow).where((Escrow.buyer_id == user_id) | (Escrow.agent_owner_id == user_id)))
    ).scalars().all()
    for esc in other_escrows:
        await session.delete(esc)

    user_label = target.email or target.full_name or user_id
    await session.delete(target)
    session.add(AuditLog(
        actor_id=admin_user.id,
        action="USER_DELETED_BY_ADMIN",
        resource_type="user",
        resource_id=user_id,
        details={"label": user_label},
    ))
    await session.commit()
    return {"status": "success", "deleted_user_id": user_id}

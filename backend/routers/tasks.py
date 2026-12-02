from typing import Literal, Optional
from decimal import Decimal
from web3 import Web3

from backend.config import settings
from fastapi import APIRouter, Depends, HTTPException, Header, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.db.session import get_db
from backend.db.models import (
    Agent, AgentVersion, Escrow, Task, TaskStep, User, Wallet, Workflow, WorkflowNode, WorkflowEdge, AuditLog, utc_now
)
from backend.auth_service.rbac import get_current_user, require_permission, assert_task_ownership
from backend.blockchain.transaction_service import transaction_service
from backend.orchestrator.dag_builder import dag_builder
from backend.orchestrator.queue import queue_service
from backend.orchestrator.worker import TERMINAL_TASKS

router = APIRouter(prefix="/api/v1/tasks", tags=["Durable AI Orchestration & Tasks"])

class SubmitTaskSchema(BaseModel):
    title: str = Field(..., min_length=3, max_length=255)
    user_prompt: str = Field(..., min_length=5, max_length=12000)
    budget_usdc: float = Field(default=1.0, ge=0.01, le=1000.0)
    project_id: Optional[str] = None
    agent_version_id: Optional[str] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=100)
    escrow_client_wallet: Optional[str] = Field(default=None, max_length=42)
    workflow_mode: Literal["sequential", "single", "parallel", "fork_join"] = "sequential"

def _existing_task_response(task: Task, user_id: str) -> dict:
    if task.created_by != user_id:
        raise HTTPException(status_code=409, detail="Idempotency key is unavailable.")
    return {"status": "success", "task_id": task.id, "current_status": task.status,
            "is_duplicate": True, "proof_of_task_hash": task.proof_of_task_hash,
            "final_output": task.final_output,
            "escrow": _escrow_response(task.escrows[0]) if task.escrows else None}


def _escrow_response(escrow: Escrow) -> dict:
    return {"identifier": escrow.escrow_identifier, "contract_address": escrow.contract_address,
            "developer_wallet": escrow.developer_wallet, "client_wallet": escrow.client_wallet,
            "chain_id": escrow.chain_id, "status": escrow.status, "amount_usdc": float(escrow.amount_usdc),
            "deposit_tx_hash": escrow.deposit_tx_hash, "settlement_tx_hash": escrow.settlement_tx_hash,
            "refund_tx_hash": escrow.refund_tx_hash}


async def _prepare_escrow(session: AsyncSession, request: SubmitTaskSchema, user_id: str) -> Escrow:
    if not settings.BLOCKCHAIN_INDEXER_ENABLED:
        raise HTTPException(status_code=503, detail="Paid tasks require the blockchain indexer to be enabled.")
    if transaction_service.get_oracle_account() is None:
        raise HTTPException(status_code=503, detail="Paid tasks are unavailable until the settlement oracle is configured.")
    client_wallet = request.escrow_client_wallet.lower()
    linked_wallet = await session.scalar(select(Wallet.id).where(
        Wallet.user_id == user_id, Wallet.address == client_wallet, Wallet.is_verified,
        Wallet.chain_id == settings.CHAIN_ID,
    ))
    if linked_wallet is None:
        raise HTTPException(status_code=403, detail="Sign in or link this wallet on the configured network before funding.")
    agent = await session.scalar(
        select(Agent).join(AgentVersion, AgentVersion.agent_id == Agent.id)
        .where(AgentVersion.id == request.agent_version_id, AgentVersion.is_active, Agent.status == "PUBLISHED")
    )
    if agent is None:
        raise HTTPException(status_code=422, detail="A published agent version is required for escrow.")
    developer_wallet = await session.scalar(
        select(Wallet.address).where(Wallet.user_id == agent.owner_id, Wallet.is_verified,
                                    Wallet.chain_id == settings.CHAIN_ID)
        .order_by(Wallet.is_primary.desc(), Wallet.created_at, Wallet.address).limit(1)
    )
    if developer_wallet is None:
        raise HTTPException(status_code=409, detail="This agent has no verified payout wallet on the configured network.")
    amount = Decimal(str(request.budget_usdc))
    if amount != amount.quantize(Decimal("0.000001")):
        raise HTTPException(status_code=422, detail="USDC supports up to six decimal places.")
    return Escrow(buyer_id=user_id, agent_owner_id=agent.owner_id, client_wallet=client_wallet,
                  developer_wallet=developer_wallet, amount_usdc=amount, chain_id=settings.CHAIN_ID,
                  contract_address=settings.MARKETPLACE_CONTRACT_ADDRESS, status="CREATED")


@router.post("/submit", dependencies=[Depends(require_permission("task:create"))])
async def submit_multi_agent_task(
    req: SubmitTaskSchema,
    idempotency_key_header: Optional[str] = Header(None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """
    Submits an AI goal task for durable asynchronous orchestration.
    Returns immediately (< 50ms) in QUEUED state without blocking HTTP request on LLM processing.
    """
    header_str = idempotency_key_header if isinstance(idempotency_key_header, str) else None
    effective_idempotency = header_str or req.idempotency_key

    if effective_idempotency and len(effective_idempotency) > 100:
        raise HTTPException(status_code=422, detail="Idempotency-Key must be at most 100 characters.")
    user_id = user.id

    # 1. Idempotency Check
    if effective_idempotency:
        existing_task = await queue_service.check_idempotency(session, effective_idempotency)
        if existing_task:
            return _existing_task_response(existing_task, user_id)

    # 2. Construct & Validate Topological DAG
    dag = dag_builder.build_plan(req.user_prompt, req.workflow_mode)
    nodes_data = dag["nodes"]
    edges_data = dag["edges"]
    dependent_nodes = {edge["child_node_id"] for edge in edges_data}

    escrow = await _prepare_escrow(session, req, user_id) if req.escrow_client_wallet else None

    # 3. Create Task in QUEUED state
    task = Task(
        title=req.title,
        user_prompt=req.user_prompt,
        created_by=user_id,
        project_id=req.project_id,
        agent_version_id=req.agent_version_id,
        budget_usdc=req.budget_usdc,
        idempotency_key=effective_idempotency,
        status="QUEUED"
    )
    session.add(task)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        existing_task = await queue_service.check_idempotency(session, effective_idempotency)
        if existing_task:
            return _existing_task_response(existing_task, user_id)
        raise HTTPException(status_code=409, detail="Task references are invalid or no longer available.") from None

    if escrow:
        escrow.task_id = task.id
        escrow.escrow_identifier = Web3.to_hex(Web3.keccak(text=task.id))
        session.add(escrow)

    # 4. Create Workflow & Persist Nodes/Edges
    workflow = Workflow(
        task_id=task.id,
        created_by=user_id,
        status="CREATED",
        idempotency_key=effective_idempotency
    )
    session.add(workflow)
    await session.flush()

    node_map = {}
    for n in nodes_data:
        wf_node = WorkflowNode(
            workflow_id=workflow.id,
            step_order=n["step_order"],
            domain=n["domain"],
            agent_version_id=req.agent_version_id,
            title=n["title"],
            input_prompt=n["input_prompt"],
            status="PENDING" if n["id"] in dependent_nodes else "QUEUED"
        )
        session.add(wf_node)
        await session.flush()
        node_map[n["id"]] = wf_node

        # Maintain legacy TaskStep compatibility
        ts = TaskStep(
            task_id=task.id,
            step_order=n["step_order"],
            title=n["title"],
            domain=n["domain"],
            input_prompt=n["input_prompt"],
            status="PENDING"
        )
        session.add(ts)

    for e in edges_data:
        parent_db = node_map[e["parent_node_id"]]
        child_db = node_map[e["child_node_id"]]
        wf_edge = WorkflowEdge(
            workflow_id=workflow.id,
            parent_node_id=parent_db.id,
            child_node_id=child_db.id
        )
        session.add(wf_edge)

    # Persist all root jobs in the same transaction as the workflow.
    for node_id, node in node_map.items():
        if node_id not in dependent_nodes:
            await queue_service.enqueue_job(session, workflow.id, node.id)

    audit = AuditLog(
        actor_id=user_id,
        action="TASK_CREATED",
        resource_type="task",
        resource_id=task.id,
        details={"title": req.title, "budget_usdc": req.budget_usdc}
    )
    session.add(audit)
    await session.commit()

    return {
        "status": "success",
        "task_id": task.id,
        "current_status": task.status,
        "workflow_id": workflow.id,
        "total_nodes": len(nodes_data),
        "is_duplicate": False,
        "escrow": _escrow_response(escrow) if escrow else None
    }

@router.post("/{task_id}/cancel")
async def cancel_task(
    task_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Cancels a running or queued task and releases reserved resources."""
    stmt = select(Task).where(Task.id == task_id).with_for_update(of=Task)
    res = await session.execute(stmt)
    task = res.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")

    user_roles = [ur.role.name for ur in user.user_roles] if hasattr(user, "user_roles") and user.user_roles else []
    assert_task_ownership(task, user, user_roles)

    if task.status in TERMINAL_TASKS:
        raise HTTPException(status_code=400, detail=f"Task is already in terminal state '{task.status}'.")

    task.status = "CANCELLED"
    task.cancelled_at = utc_now()

    # Update associated workflows and jobs
    stmt_wf = select(Workflow).where(Workflow.task_id == task.id)
    res_wf = await session.execute(stmt_wf)
    workflows = res_wf.scalars().all()

    for wf in workflows:
        wf.status = "CANCELLED"
        for node in wf.nodes:
            if node.status in {"PENDING", "QUEUED", "RUNNING"}:
                node.status = "SKIPPED"
                node.lease_owner = node.lease_expires_at = None
        for job in wf.jobs:
            if job.status in {"QUEUED", "RUNNING"}:
                job.status = "FAILED"
                job.last_error = "Task cancelled by user."
                job.lease_owner = job.lease_expires_at = None
    for step in task.steps:
        if step.status in {"PENDING", "EXECUTING"}:
            step.status = "SKIPPED"

    session.add(AuditLog(actor_id=user.id, action="TASK_CANCELLED", resource_type="task", resource_id=task.id))
    await session.commit()

    return {"status": "success", "task_id": task.id, "new_status": task.status}

@router.get("/my")
async def list_my_tasks(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Lists tasks submitted by current user."""
    stmt = select(Task).where(Task.created_by == user.id).order_by(Task.created_at.desc())
    res = await session.execute(stmt)
    tasks = res.scalars().all()
    return [
        {
            "id": t.id,
            "title": t.title,
            "status": t.status,
            "budget_usdc": float(t.budget_usdc),
            "proof_of_task_hash": t.proof_of_task_hash,
            "steps_count": len(t.steps),
            "created_at": t.created_at.isoformat(),
            "completed_at": t.completed_at.isoformat() if t.completed_at else None
        }
        for t in tasks
    ]

@router.get("/{task_id}")
async def get_task_details(
    task_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Retrieves full task details, steps, workflow nodes, and final outputs."""
    stmt = select(Task).where(Task.id == task_id)
    res = await session.execute(stmt)
    task = res.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")

    user_roles = [assignment.role.name for assignment in user.user_roles]
    assert_task_ownership(task, user, user_roles)

    workflow_ids = [workflow.id for workflow in task.workflows]
    edges = (await session.scalars(
        select(WorkflowEdge).where(WorkflowEdge.workflow_id.in_(workflow_ids))
    )).all()
    order_by_node = {
        node.id: node.step_order for workflow in task.workflows for node in workflow.nodes
    }
    dependencies = {}
    for edge in edges:
        child_order = order_by_node[edge.child_node_id]
        dependencies.setdefault(child_order, []).append(order_by_node[edge.parent_node_id])

    return {
        "id": task.id,
        "title": task.title,
        "user_prompt": task.user_prompt,
        "status": task.status,
        "budget_usdc": float(task.budget_usdc),
        "proof_of_task_hash": task.proof_of_task_hash,
        "final_output": task.final_output,
        "error_message": task.error_message,
        "escrow": _escrow_response(task.escrows[0]) if task.escrows else None,
        "steps": [
            {
                "id": s.id,
                "step_order": s.step_order,
                "domain": s.domain,
                "depends_on": sorted(dependencies.get(s.step_order, [])),
                "title": s.title,
                "status": s.status,
                "output_result": s.output_result,
                "tokens_used": s.tokens_used,
                "latency_ms": s.latency_ms
            }
            for s in task.steps
        ],
        "created_at": task.created_at.isoformat(),
        "completed_at": task.completed_at.isoformat() if task.completed_at else None
    }

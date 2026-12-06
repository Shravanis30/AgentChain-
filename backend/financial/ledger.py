from typing import Dict, Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from decimal import Decimal

from backend.db.models import (
    LedgerAccount, LedgerEntry, Settlement, Escrow, User, AuditLog
)
from backend.config import settings

class FinancialLedgerService:
    """Double-entry immutable accounting ledger for platform revenues, escrows, and payouts."""

    @staticmethod
    async def get_or_create_account(
        session: AsyncSession,
        account_type: str,
        user_id: Optional[str] = None
    ) -> LedgerAccount:
        """Retrieves or provisions an isolated ledger account."""
        if user_id:
            stmt = select(LedgerAccount).where(
                LedgerAccount.user_id == user_id,
                LedgerAccount.account_type == account_type
            )
        else:
            stmt = select(LedgerAccount).where(
                LedgerAccount.user_id == None,
                LedgerAccount.account_type == account_type
            )

        res = await session.execute(stmt)
        account = res.scalar_one_or_none()

        if not account:
            account = LedgerAccount(
                user_id=user_id,
                account_type=account_type,
                currency="USDC",
                balance=0.0
            )
            session.add(account)
            await session.flush()

            # Provide a local-demo starter balance on first creation in dev/local environments only
            if (
                account_type == "USER_USDC_BALANCE"
                and user_id
                and settings.ENVIRONMENT.lower() in {"development", "dev", "local"}
            ):
                starter_amt = 25.0
                account.balance = starter_amt
                session.add(LedgerEntry(
                    account_id=account.id,
                    reference_id=f"starter:{user_id}",
                    entry_type="CREDIT",
                    amount=starter_amt,
                    balance_after=starter_amt,
                    description="Initial local demo USDC balance",
                ))
                await session.flush()

        return account

    async def record_task_settlement(
        self,
        session: AsyncSession,
        task_id: str,
        developer_id: str,
        gross_amount_usdc: float,
        proof_hash: str,
        agent_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Executes idempotent 85/10/5 double-entry revenue distribution:
        - 85% to Agent Developer
        - 10% to Staking Pool
        - 5% to DAO Treasury
        """
        existing = (await session.execute(
            select(LedgerEntry).where(LedgerEntry.reference_id == task_id).limit(1)
        )).scalar_one_or_none()
        if existing is not None:
            gross = Decimal(str(gross_amount_usdc))
            dev_amt = (gross * Decimal(str(settings.DEV_SPLIT_BPS))) / Decimal("10000")
            staker_amt = (gross * Decimal(str(settings.STAKER_SPLIT_BPS))) / Decimal("10000")
            dao_amt = gross - dev_amt - staker_amt
            return {
                "idempotent_skip": True,
                "task_id": task_id,
                "gross_usdc": float(gross),
                "developer_payout_usdc": float(dev_amt),
                "staking_amount_usdc": float(staker_amt),
                "dao_amount_usdc": float(dao_amt),
            }

        gross = Decimal(str(gross_amount_usdc))
        dev_amt = (gross * Decimal(str(settings.DEV_SPLIT_BPS))) / Decimal("10000")
        staker_amt = (gross * Decimal(str(settings.STAKER_SPLIT_BPS))) / Decimal("10000")
        dao_amt = gross - dev_amt - staker_amt

        # 1. Developer Account
        dev_acc = await self.get_or_create_account(session, "DEVELOPER_EARNINGS", user_id=developer_id)
        dev_acc.balance = float(Decimal(str(dev_acc.balance)) + dev_amt)
        entry_dev = LedgerEntry(
            account_id=dev_acc.id,
            reference_id=task_id,
            entry_type="CREDIT",
            amount=float(dev_amt),
            balance_after=dev_acc.balance,
            description=f"85% Developer payout for task {task_id}"
        )
        session.add(entry_dev)

        # 2. Staking Pool Account
        staker_acc = await self.get_or_create_account(session, "STAKING_POOL")
        staker_acc.balance = float(Decimal(str(staker_acc.balance)) + staker_amt)
        entry_staker = LedgerEntry(
            account_id=staker_acc.id,
            reference_id=task_id,
            entry_type="CREDIT",
            amount=float(staker_amt),
            balance_after=staker_acc.balance,
            description=f"10% Staking pool yield for task {task_id}"
        )
        session.add(entry_staker)

        # 3. DAO Treasury Account
        dao_acc = await self.get_or_create_account(session, "DAO_TREASURY")
        dao_acc.balance = float(Decimal(str(dao_acc.balance)) + dao_amt)
        entry_dao = LedgerEntry(
            account_id=dao_acc.id,
            reference_id=task_id,
            entry_type="CREDIT",
            amount=float(dao_amt),
            balance_after=dao_acc.balance,
            description=f"5% DAO treasury protocol fee for task {task_id}"
        )
        session.add(entry_dao)

        await session.flush()

    async def record_workspace_lease_settlement(
        self,
        session: AsyncSession,
        lease_id: str,
        developer_id: str,
        gross_amount_usdc: float,
        workspace_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Executes idempotent 85/10/5 double-entry revenue distribution for workspace rental:
        - 85% to Workspace Developer/Owner
        - 10% to Platform Treasury / Staking Pool
        - 5% to DAO Governance Treasury
        """
        existing = (await session.execute(
            select(LedgerEntry).where(LedgerEntry.reference_id == lease_id).limit(1)
        )).scalar_one_or_none()
        if existing is not None:
            gross = Decimal(str(gross_amount_usdc))
            dev_amt = (gross * Decimal("8500")) / Decimal("10000")
            platform_amt = (gross * Decimal("1000")) / Decimal("10000")
            dao_amt = gross - dev_amt - platform_amt
            return {
                "idempotent_skip": True,
                "lease_id": lease_id,
                "gross_usdc": float(gross),
                "developer_payout_usdc": float(dev_amt),
                "platform_fee_usdc": float(platform_amt),
                "dao_fee_usdc": float(dao_amt),
            }

        gross = Decimal(str(gross_amount_usdc))
        dev_amt = (gross * Decimal("8500")) / Decimal("10000")
        platform_amt = (gross * Decimal("1000")) / Decimal("10000")
        dao_amt = gross - dev_amt - platform_amt

        # 1. Developer / Workspace Owner Account
        dev_acc = await self.get_or_create_account(session, "DEVELOPER_EARNINGS", user_id=developer_id)
        dev_acc.balance = float(Decimal(str(dev_acc.balance)) + dev_amt)
        entry_dev = LedgerEntry(
            account_id=dev_acc.id,
            reference_id=lease_id,
            entry_type="CREDIT",
            amount=float(dev_amt),
            balance_after=dev_acc.balance,
            description=f"85% Workspace owner payout for lease {lease_id}"
        )
        session.add(entry_dev)

        # 2. Platform Treasury Account
        platform_acc = await self.get_or_create_account(session, "PLATFORM_TREASURY")
        platform_acc.balance = float(Decimal(str(platform_acc.balance)) + platform_amt)
        entry_platform = LedgerEntry(
            account_id=platform_acc.id,
            reference_id=lease_id,
            entry_type="CREDIT",
            amount=float(platform_amt),
            balance_after=platform_acc.balance,
            description=f"10% Platform treasury fee for lease {lease_id}"
        )
        session.add(entry_platform)

        # 3. DAO Treasury Account
        dao_acc = await self.get_or_create_account(session, "DAO_TREASURY")
        dao_acc.balance = float(Decimal(str(dao_acc.balance)) + dao_amt)
        entry_dao = LedgerEntry(
            account_id=dao_acc.id,
            reference_id=lease_id,
            entry_type="CREDIT",
            amount=float(dao_amt),
            balance_after=dao_acc.balance,
            description=f"5% DAO governance cut for lease {lease_id}"
        )
        session.add(entry_dao)

        await session.flush()

        return {
            "lease_id": lease_id,
            "gross_usdc": float(gross),
            "developer_payout_usdc": float(dev_amt),
            "platform_fee_usdc": float(platform_amt),
            "dao_fee_usdc": float(dao_amt)
        }

    async def get_user_balance(self, session: AsyncSession, user_id: str) -> float:
        acc = await self.get_or_create_account(session, "DEVELOPER_EARNINGS", user_id=user_id)
        return float(acc.balance)

    async def get_buyer_balance(self, session: AsyncSession, user_id: str) -> float:
        acc = await self.get_or_create_account(session, "USER_USDC_BALANCE", user_id=user_id)
        return float(acc.balance)

    async def credit_buyer_balance(
        self,
        session: AsyncSession,
        user_id: str,
        amount_usdc: float,
        reference_id: str,
        description: str = "Demo USDC top-up",
    ) -> Dict[str, Any]:
        acc = await self.get_or_create_account(session, "USER_USDC_BALANCE", user_id=user_id)
        existing = (
            await session.execute(
                select(LedgerEntry)
                .where(LedgerEntry.account_id == acc.id, LedgerEntry.reference_id == reference_id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {"idempotent_skip": True, "balance_usdc": float(acc.balance)}

        amt = Decimal(str(amount_usdc))
        acc.balance = float(Decimal(str(acc.balance)) + amt)
        session.add(LedgerEntry(
            account_id=acc.id,
            reference_id=reference_id,
            entry_type="CREDIT",
            amount=float(amt),
            balance_after=acc.balance,
            description=description,
        ))
        await session.flush()
        return {"idempotent_skip": False, "credited_usdc": float(amt), "balance_usdc": float(acc.balance)}

    async def debit_buyer_balance(
        self,
        session: AsyncSession,
        user_id: str,
        amount_usdc: float,
        reference_id: str,
        description: str,
    ) -> Dict[str, Any]:
        acc = await self.get_or_create_account(session, "USER_USDC_BALANCE", user_id=user_id)
        existing = (
            await session.execute(
                select(LedgerEntry)
                .where(LedgerEntry.account_id == acc.id, LedgerEntry.reference_id == reference_id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {"idempotent_skip": True, "balance_usdc": float(acc.balance)}

        amt = Decimal(str(amount_usdc))
        current = Decimal(str(acc.balance))
        if current < amt:
            raise ValueError(f"Insufficient USDC wallet balance ({float(current):.4f} < {float(amt):.4f}).")

        acc.balance = float(current - amt)
        session.add(LedgerEntry(
            account_id=acc.id,
            reference_id=reference_id,
            entry_type="DEBIT",
            amount=float(amt),
            balance_after=acc.balance,
            description=description,
        ))
        await session.flush()
        return {"idempotent_skip": False, "debited_usdc": float(amt), "balance_usdc": float(acc.balance)}

    async def record_multi_agent_settlement(
        self,
        session: AsyncSession,
        task_id: str,
        contributions: list[tuple[str, float]],
        proof_hash: str,
    ) -> Dict[str, Any]:
        """Distributes multi-agent DAG revenue per contributing node (85% owners / 10% stakers / 5% DAO)."""
        settlement_ref = f"dag-settle:{task_id}"
        existing = (
            await session.execute(
                select(LedgerEntry).where(LedgerEntry.reference_id == settlement_ref).limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {"idempotent_skip": True, "task_id": task_id}

        grouped_dev_gross: Dict[str, Decimal] = {}
        total_gross = Decimal("0")
        for dev_id, node_price in contributions:
            amt = Decimal(str(node_price or 0))
            if amt <= 0 or not dev_id:
                continue
            total_gross += amt
            grouped_dev_gross[dev_id] = grouped_dev_gross.get(dev_id, Decimal("0")) + amt

        if total_gross <= 0:
            return {"idempotent_skip": False, "task_id": task_id, "gross_usdc": 0.0}

        total_dev_paid = Decimal("0")
        for dev_id, dev_gross in grouped_dev_gross.items():
            dev_share = (dev_gross * Decimal(str(settings.DEV_SPLIT_BPS))) / Decimal("10000")
            total_dev_paid += dev_share
            dev_acc = await self.get_or_create_account(session, "DEVELOPER_EARNINGS", user_id=dev_id)
            dev_acc.balance = float(Decimal(str(dev_acc.balance)) + dev_share)
            session.add(LedgerEntry(
                account_id=dev_acc.id,
                reference_id=settlement_ref,
                entry_type="CREDIT",
                amount=float(dev_share),
                balance_after=dev_acc.balance,
                description=f"85% Multi-Agent DAG creator payout for task {task_id} ({proof_hash[:12]})",
            ))

        staker_amt = (total_gross * Decimal(str(settings.STAKER_SPLIT_BPS))) / Decimal("10000")
        dao_amt = total_gross - total_dev_paid - staker_amt

        staker_acc = await self.get_or_create_account(session, "STAKING_POOL")
        staker_acc.balance = float(Decimal(str(staker_acc.balance)) + staker_amt)
        session.add(LedgerEntry(
            account_id=staker_acc.id,
            reference_id=settlement_ref,
            entry_type="CREDIT",
            amount=float(staker_amt),
            balance_after=staker_acc.balance,
            description=f"10% Staking pool share for multi-agent DAG task {task_id}",
        ))

        dao_acc = await self.get_or_create_account(session, "DAO_TREASURY")
        dao_acc.balance = float(Decimal(str(dao_acc.balance)) + dao_amt)
        session.add(LedgerEntry(
            account_id=dao_acc.id,
            reference_id=settlement_ref,
            entry_type="CREDIT",
            amount=float(dao_amt),
            balance_after=dao_acc.balance,
            description=f"5% DAO treasury fee for multi-agent DAG task {task_id}",
        ))

        await session.flush()
        return {
            "idempotent_skip": False,
            "task_id": task_id,
            "gross_usdc": float(total_gross),
            "developer_payout_usdc": float(total_dev_paid),
            "staking_amount_usdc": float(staker_amt),
            "dao_amount_usdc": float(dao_amt),
        }

ledger_service = FinancialLedgerService()

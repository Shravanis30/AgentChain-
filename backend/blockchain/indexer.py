import logging
import asyncio
import time
from typing import Dict, Any, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from web3 import AsyncWeb3, Web3
from eth_utils import keccak
from decimal import Decimal

from backend.config import settings
from backend.db.session import async_session_factory
from backend.db.models import Escrow, IndexerState, AuditLog, utc_now
from backend.blockchain.provider import provider_service
from backend.financial.ledger import ledger_service

logger = logging.getLogger("agentchain.blockchain.indexer")

ESCROW_VIEW_ABI = [
    {
        "inputs": [{"name": "", "type": "bytes32"}],
        "name": "escrows",
        "outputs": [
            {"name": "taskId", "type": "bytes32"},
            {"name": "client", "type": "address"},
            {"name": "developer", "type": "address"},
            {"name": "amountUSDC", "type": "uint256"},
            {"name": "proofHash", "type": "bytes32"},
            {"name": "createdAt", "type": "uint256"},
            {"name": "deadline", "type": "uint256"},
            {"name": "status", "type": "uint8"},
        ],
        "stateMutability": "view",
        "type": "function",
    }
]

# Event Signature Hashes (keccak256 of Solidity event signatures)
ESCROW_LOCKED_TOPIC = "0x" + keccak(text="EscrowLocked(bytes32,address,address,uint256,uint256)").hex()
ESCROW_SETTLED_TOPIC = "0x" + keccak(text="EscrowSettled(bytes32,address,bytes32,uint256,uint256,uint256)").hex()
ESCROW_REFUNDED_TOPIC = "0x" + keccak(text="EscrowRefunded(bytes32,address,uint256,string)").hex()
DISPUTE_RAISED_TOPIC = "0x" + keccak(text="DisputeRaised(bytes32,address,string)").hex()
DISPUTE_RESOLVED_TOPIC = "0x" + keccak(text="DisputeResolved(bytes32,uint8,uint256)").hex()

def _expected_atomic_usdc(escrow: Escrow) -> int:
    """Converts persisted USDC amount into exact 6-decimal atomic micro-units without float drift."""
    return int((Decimal(str(escrow.amount_usdc)) * Decimal(1_000_000)).quantize(Decimal("1")))


class BlockchainIndexerService:
    """Production Blockchain Event Indexer with Reorg Safety & Two-Phase Settlement Consistency."""

    def __init__(self):
        self.chain_id = settings.CHAIN_ID
        self.contract_address = settings.MARKETPLACE_CONTRACT_ADDRESS.lower()
        self.confirmation_depth = settings.CONFIRMATION_DEPTH
        self.reorg_limit = settings.REORG_LIMIT
        self._running = False
        self._block_hash_cache: Dict[int, str] = {}

    async def get_or_create_indexer_state(self, session: AsyncSession) -> IndexerState:
        """Retrieves or initializes indexer state tracking record in DB."""
        stmt = select(IndexerState).where(
            IndexerState.chain_id == self.chain_id,
            IndexerState.contract_address == self.contract_address
        )
        res = await session.execute(stmt)
        state = res.scalar_one_or_none()

        if not state:
            state = IndexerState(
                chain_id=self.chain_id,
                contract_address=self.contract_address,
                last_processed_block=settings.INDEXER_START_BLOCK - 1
            )
            session.add(state)
            await session.commit()

        return state

    async def process_event_log(self, session: AsyncSession, log: Dict[str, Any]) -> None:
        """Processes an individual contract event log idempotently."""
        topics = log.get("topics", [])
        if not topics:
            return

        topic0 = Web3.to_hex(topics[0]) if isinstance(topics[0], bytes) else str(topics[0])
        tx_hash = log.get("transactionHash")
        hex_tx_hash = Web3.to_hex(tx_hash) if isinstance(tx_hash, bytes) else str(tx_hash)
        block_number = int(log.get("blockNumber", 0))

        # Task ID is indexed as topic[1] in Escrow events
        task_id_bytes = Web3.to_hex(topics[1]) if len(topics) > 1 and isinstance(topics[1], bytes) else (str(topics[1]) if len(topics) > 1 else None)

        if topic0.lower() == ESCROW_LOCKED_TOPIC.lower():
            logger.info(f"[INDEXER] Event EscrowLocked observed in tx {hex_tx_hash} at block {block_number}")
            if task_id_bytes:
                stmt = select(Escrow).where(Escrow.escrow_identifier == task_id_bytes)
                res = await session.execute(stmt)
                escrow = res.scalar_one_or_none()
                if escrow and escrow.status == "CREATED":
                    if len(topics) != 4 or not log.get("data"):
                        return
                    client = Web3.to_hex(topics[2]) if isinstance(topics[2], bytes) else topics[2]
                    developer = Web3.to_hex(topics[3]) if isinstance(topics[3], bytes) else topics[3]
                    data = Web3.to_hex(log["data"]) if isinstance(log["data"], bytes) else log["data"]
                    if (client[-40:].lower() != escrow.client_wallet[2:].lower()
                            or developer[-40:].lower() != escrow.developer_wallet[2:].lower()
                            or int(data[2:66], 16) != _expected_atomic_usdc(escrow)
                            or escrow.chain_id != self.chain_id
                            or escrow.contract_address.lower() != self.contract_address):
                        logger.warning("Escrow funding event does not match the prepared intent: %s", hex_tx_hash)
                        return
                    escrow.status = "FUNDED"
                    escrow.deposit_tx_hash = hex_tx_hash
                    escrow.deposit_block_number = block_number
                    escrow.funded_at = utc_now()
                    await session.commit()

        elif topic0.lower() == ESCROW_SETTLED_TOPIC.lower():
            logger.info(f"[INDEXER] Event EscrowSettled observed in tx {hex_tx_hash} at block {block_number}")
            if task_id_bytes:
                stmt = select(Escrow).where(Escrow.escrow_identifier == task_id_bytes)
                res = await session.execute(stmt)
                escrow = res.scalar_one_or_none()

                if escrow and escrow.status not in {"SETTLED", "REFUNDED"}:
                    escrow.status = "SETTLED"
                    escrow.settlement_tx_hash = hex_tx_hash
                    escrow.settlement_block_number = block_number
                    escrow.settled_at = utc_now()

                    # Execute Two-Phase Ledger Settlement
                    await ledger_service.record_task_settlement(
                        session=session,
                        task_id=escrow.task_id,
                        developer_id=escrow.agent_owner_id or "dev-system",
                        gross_amount_usdc=escrow.amount_usdc,
                        proof_hash=escrow.escrow_identifier or "verified",
                        agent_id=None
                    )
                    await session.commit()

        elif topic0.lower() == ESCROW_REFUNDED_TOPIC.lower():
            logger.info(f"[INDEXER] Event EscrowRefunded observed in tx {hex_tx_hash} at block {block_number}")
            if task_id_bytes:
                stmt = select(Escrow).where(Escrow.escrow_identifier == task_id_bytes)
                res = await session.execute(stmt)
                escrow = res.scalar_one_or_none()
                if escrow and escrow.status not in {"SETTLED", "REFUNDED"}:
                    escrow.status = "REFUNDED"
                    escrow.refund_tx_hash = hex_tx_hash
                    escrow.refund_block_number = block_number
                    escrow.refunded_at = utc_now()
                    await session.commit()

        elif topic0.lower() == DISPUTE_RAISED_TOPIC.lower():
            logger.info(f"[INDEXER] Event DisputeRaised observed in tx {hex_tx_hash} at block {block_number}")
            if task_id_bytes:
                stmt = select(Escrow).where(Escrow.escrow_identifier == task_id_bytes)
                res = await session.execute(stmt)
                escrow = res.scalar_one_or_none()
                if escrow and escrow.status not in {"SETTLED", "REFUNDED", "DISPUTED"}:
                    escrow.status = "DISPUTED"
                    session.add(AuditLog(
                        actor_id=escrow.buyer_id,
                        action="ONCHAIN_DISPUTE_RAISED",
                        resource_type="escrow",
                        resource_id=escrow.id,
                        details={"tx_hash": hex_tx_hash, "block_number": block_number},
                    ))
                    await session.commit()

        elif topic0.lower() == DISPUTE_RESOLVED_TOPIC.lower():
            logger.info(f"[INDEXER] Event DisputeResolved observed in tx {hex_tx_hash} at block {block_number}")
            if task_id_bytes:
                stmt = select(Escrow).where(Escrow.escrow_identifier == task_id_bytes)
                res = await session.execute(stmt)
                escrow = res.scalar_one_or_none()
                raw_data = log.get("data")
                hex_data = Web3.to_hex(raw_data) if isinstance(raw_data, bytes) else str(raw_data or "")
                if escrow and escrow.status not in {"SETTLED", "REFUNDED"} and len(hex_data) >= 66:
                    final_status_code = int(hex_data[2:66], 16)
                    if final_status_code == 2:  # EscrowStatus.SETTLED
                        escrow.status = "SETTLED"
                        escrow.settlement_tx_hash = hex_tx_hash
                        escrow.settlement_block_number = block_number
                        escrow.settled_at = utc_now()
                        await ledger_service.record_task_settlement(
                            session=session,
                            task_id=escrow.task_id,
                            developer_id=escrow.agent_owner_id or "dev-system",
                            gross_amount_usdc=escrow.amount_usdc,
                            proof_hash=escrow.escrow_identifier or "dispute-resolved",
                            agent_id=None,
                        )
                        await session.commit()
                    elif final_status_code == 3:  # EscrowStatus.REFUNDED
                        escrow.status = "REFUNDED"
                        escrow.refund_tx_hash = hex_tx_hash
                        escrow.refund_block_number = block_number
                        escrow.refunded_at = utc_now()
                        await session.commit()

    async def reconcile_created_escrow(
        self,
        session: AsyncSession,
        escrow: Escrow,
        tx_hash: Optional[str] = None,
    ) -> bool:
        """
        Directly verifies a CREATED escrow against on-chain receipt logs or contract state
        so execution starts immediately without waiting for slow historical block catch-up.
        """
        if escrow.status != "CREATED":
            return escrow.status in {"FUNDED", "SETTLEMENT_PENDING", "SETTLED"}

        contract_addr = (escrow.contract_address or self.contract_address).lower()
        if escrow.chain_id != self.chain_id or contract_addr != self.contract_address or not escrow.escrow_identifier:
            return False

        w3 = provider_service.get_w3()
        if await w3.eth.chain_id != self.chain_id:
            return False

        # Fast path 1: verify explicit transaction receipt submitted by the client wallet
        if tx_hash:
            try:
                receipt = await w3.eth.get_transaction_receipt(tx_hash)
            except Exception as exc:
                logger.debug("Receipt lookup pending for %s: %s", tx_hash, exc)
                receipt = None
            if receipt and int(receipt.get("status", 0)) == 1:
                for log in receipt.get("logs", []):
                    log_addr = str(log.get("address", "")).lower()
                    if log_addr == contract_addr:
                        await self.process_event_log(session, log)
                        if escrow.status == "FUNDED":
                            return True

        # Fast path 2: read canonical contract escrows(bytes32) mapping directly
        contract = w3.eth.contract(
            address=Web3.to_checksum_address(contract_addr),
            abi=ESCROW_VIEW_ABI,
        )
        onchain = await contract.functions.escrows(escrow.escrow_identifier).call()
        _, onchain_client, onchain_dev, onchain_amount, _, _, _, onchain_status = onchain
        expected_amount = _expected_atomic_usdc(escrow)
        if (
            int(onchain_status) not in {1, 2}  # 1=LOCKED, 2=SETTLED
            or onchain_client.lower() != escrow.client_wallet.lower()
            or onchain_dev.lower() != escrow.developer_wallet.lower()
            or int(onchain_amount) != expected_amount
        ):
            return False

        # Try to resolve exact EscrowLocked tx hash & block from recent blocks
        try:
            latest_block = await w3.eth.block_number
            from_block = max(0, latest_block - 5000)
            logs = await w3.eth.get_logs({
                "fromBlock": from_block,
                "toBlock": latest_block,
                "address": Web3.to_checksum_address(contract_addr),
                "topics": [ESCROW_LOCKED_TOPIC, escrow.escrow_identifier],
            })
            for log in logs:
                await self.process_event_log(session, log)
                if escrow.status == "FUNDED":
                    return True
        except Exception as exc:
            logger.debug("Recent log lookup fallback for %s: %s", escrow.id, exc)

        escrow.status = "FUNDED"
        if tx_hash and not escrow.deposit_tx_hash:
            escrow.deposit_tx_hash = tx_hash
        elif not escrow.deposit_tx_hash:
            escrow.deposit_tx_hash = f"verified:{escrow.escrow_identifier}"
        escrow.funded_at = utc_now()
        await session.commit()
        return True

    async def _scan_batch(self) -> bool:
        """Scans one batch of blocks; returns True if caught up to safe confirmation depth."""
        w3 = provider_service.get_w3()
        if await w3.eth.chain_id != self.chain_id:
            raise RuntimeError("RPC chain does not match the configured indexer chain.")
        latest_block = await w3.eth.block_number

        async with async_session_factory() as session:
            state = await self.get_or_create_indexer_state(session)
            start_block = state.last_processed_block + 1
            safe_block = max(0, latest_block - self.confirmation_depth)

            if start_block > safe_block:
                return True # Caught up to safe confirmation depth

            batch_size = 1000 if (safe_block - start_block) > 200 else 100
            end_block = min(safe_block, start_block + batch_size)
            logger.info(f"[INDEXER] Scanning blocks {start_block} to {end_block} (Safe block: {safe_block})")

            # Check Reorg
            if start_block > 0 and start_block - 1 in self._block_hash_cache:
                prev_block = await w3.eth.get_block(start_block - 1)
                prev_hash = prev_block["hash"].hex()
                if prev_hash != self._block_hash_cache[start_block - 1]:
                    logger.warning(f"[INDEXER REORG DETECTED] Block {start_block - 1} hash mismatch! Rolling back...")
                    state.last_processed_block = max(0, start_block - self.reorg_limit)
                    await session.commit()
                    return False

            logs = await w3.eth.get_logs({
                "fromBlock": start_block,
                "toBlock": end_block,
                "address": Web3.to_checksum_address(self.contract_address)
            })
            end_block_header = await w3.eth.get_block(end_block)

            for log in logs:
                await self.process_event_log(session, log)

            state.last_processed_block = end_block
            await session.commit()

            self._block_hash_cache[end_block] = end_block_header["hash"].hex()

            # Evict old cache
            min_keep = max(0, end_block - self.reorg_limit)
            self._block_hash_cache = {b: h for b, h in self._block_hash_cache.items() if b >= min_keep}
            return end_block >= safe_block

    async def scan_blocks(self) -> None:
        """Scans block ranges with confirmation depth and reorg detection."""
        await self._scan_batch()

    async def run_loop(self) -> None:
        """Main indexer background polling loop with exponential backoff on RPC error."""
        self._running = True
        logger.info(f"[INDEXER STARTED] Polling contract {self.contract_address} every {settings.INDEXER_POLL_INTERVAL_SECONDS}s")

        consecutive_errors = 0
        while self._running:
            try:
                caught_up = await self._scan_batch()
                consecutive_errors = 0
                await asyncio.sleep(settings.INDEXER_POLL_INTERVAL_SECONDS if caught_up else 0.1)
            except Exception as e:
                consecutive_errors += 1
                backoff = min(60, (2 ** consecutive_errors))
                logger.error(f"[INDEXER RPC ERROR] Attempt {consecutive_errors}: {e}. Retrying in {backoff}s...")
                await asyncio.sleep(backoff)

    def stop(self) -> None:
        self._running = False

indexer_service = BlockchainIndexerService()

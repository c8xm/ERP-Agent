"""Immutable double-entry inventory engine with row locking, optimistic locking,
idempotency deduplication, and ledger-to-balance reconciliation.
"""

from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.core.exceptions import (
    IdempotencyConflictError,
    InsufficientStockError,
    NotFoundError,
    OptimisticLockError,
)
from erp_agent.db.base import utcnow
from erp_agent.db.models import InventoryBalance, InventoryLedger, ProductSKU, Warehouse
from erp_agent.ports.erp import (
    InventoryEventType,
    InventoryLedgerEntryView,
    InventoryMovementRequest,
    ReconciliationDiscrepancy,
    ReconciliationReport,
    StockSnapshotView,
)


def _compute_deltas(event_type: InventoryEventType, qty: int) -> tuple[int, int]:
    """Return (delta_on_hand, delta_reserved) for an inventory movement."""
    if event_type == InventoryEventType.INBOUND:
        return qty, 0
    if event_type == InventoryEventType.OUTBOUND_ADJUST:
        return -qty, 0
    if event_type == InventoryEventType.RESERVE:
        return 0, qty
    if event_type == InventoryEventType.RELEASE:
        return 0, -qty
    if event_type == InventoryEventType.COMMIT:
        return -qty, -qty
    raise ValueError(f"Unsupported inventory event_type: {event_type}")


def _is_transient_lock_error(exc: OperationalError) -> bool:
    msg = str(exc).lower()
    return (
        "database is locked" in msg
        or "deadlock" in msg
        or "could not serialize" in msg
        or "lock timeout" in msg
    )


class InventoryEngine:
    """Concurrency-safe double-entry stock engine.

    Concurrency defense-in-depth:
    1. PostgreSQL row-level `SELECT ... FOR UPDATE` lock.
    2. Conditional atomic `UPDATE ... WHERE version = :expected_version`
       combined with stock availability guard `(on_hand_qty - reserved_qty) >= qty`
       (guarantees zero overselling even on dialects without FOR UPDATE like SQLite).
    3. DB-level `CHECK (on_hand_qty >= 0 AND reserved_qty >= 0 AND on_hand_qty >= reserved_qty)`.
    4. Unique `(tenant_id, idempotency_key)` on immutable `inventory_ledger`.
    """

    def __init__(self, session: AsyncSession, *, max_retries: int = 25) -> None:
        self._session = session
        self._max_retries = max_retries

    async def inbound(
        self,
        tenant_id: str,
        req: InventoryMovementRequest,
        *,
        auto_commit: bool = True,
    ) -> StockSnapshotView:
        return await self._apply_movement(
            tenant_id, req, InventoryEventType.INBOUND, auto_commit=auto_commit
        )

    async def reserve(
        self,
        tenant_id: str,
        req: InventoryMovementRequest,
        *,
        auto_commit: bool = True,
    ) -> StockSnapshotView:
        return await self._apply_movement(
            tenant_id, req, InventoryEventType.RESERVE, auto_commit=auto_commit
        )

    async def release(
        self,
        tenant_id: str,
        req: InventoryMovementRequest,
        *,
        auto_commit: bool = True,
    ) -> StockSnapshotView:
        return await self._apply_movement(
            tenant_id, req, InventoryEventType.RELEASE, auto_commit=auto_commit
        )

    async def commit(
        self,
        tenant_id: str,
        req: InventoryMovementRequest,
        *,
        auto_commit: bool = True,
    ) -> StockSnapshotView:
        return await self._apply_movement(
            tenant_id, req, InventoryEventType.COMMIT, auto_commit=auto_commit
        )

    async def outbound_adjust(
        self,
        tenant_id: str,
        req: InventoryMovementRequest,
        *,
        auto_commit: bool = True,
    ) -> StockSnapshotView:
        return await self._apply_movement(
            tenant_id, req, InventoryEventType.OUTBOUND_ADJUST, auto_commit=auto_commit
        )

    async def get_snapshot(
        self, tenant_id: str, *, warehouse_id: str, sku_id: str
    ) -> StockSnapshotView:
        balance = await self._session.scalar(
            select(InventoryBalance).where(
                InventoryBalance.tenant_id == tenant_id,
                InventoryBalance.warehouse_id == warehouse_id,
                InventoryBalance.sku_id == sku_id,
            )
        )
        if balance is None:
            raise NotFoundError(
                f"Inventory balance not found for warehouse '{warehouse_id}', sku '{sku_id}'."
            )
        return self._to_snapshot(balance)

    async def list_ledger(
        self,
        tenant_id: str,
        *,
        warehouse_id: str | None = None,
        sku_id: str | None = None,
        limit: int = 100,
    ) -> list[InventoryLedgerEntryView]:
        stmt = select(InventoryLedger).where(InventoryLedger.tenant_id == tenant_id)
        if warehouse_id:
            stmt = stmt.where(InventoryLedger.warehouse_id == warehouse_id)
        if sku_id:
            stmt = stmt.where(InventoryLedger.sku_id == sku_id)
        stmt = stmt.order_by(InventoryLedger.created_at.desc()).limit(limit)
        rows = (await self._session.scalars(stmt)).all()
        return [
            InventoryLedgerEntryView(
                id=r.id,
                tenant_id=r.tenant_id,
                warehouse_id=r.warehouse_id,
                sku_id=r.sku_id,
                event_type=InventoryEventType(r.event_type),
                qty_delta_on_hand=r.qty_delta_on_hand,
                qty_delta_reserved=r.qty_delta_reserved,
                balance_on_hand_after=r.balance_on_hand_after,
                balance_reserved_after=r.balance_reserved_after,
                reference_type=r.reference_type,
                reference_id=r.reference_id,
                idempotency_key=r.idempotency_key,
                operator=r.operator,
                note=r.note,
                created_at=r.created_at,
            )
            for r in rows
        ]

    async def reconcile(self, tenant_id: str) -> ReconciliationReport:
        """Compare aggregated immutable ledger deltas against inventory_balances."""
        balances = (
            await self._session.scalars(
                select(InventoryBalance).where(InventoryBalance.tenant_id == tenant_id)
            )
        ).all()
        balance_map: dict[tuple[str, str], tuple[int, int]] = {
            (b.warehouse_id, b.sku_id): (b.on_hand_qty, b.reserved_qty) for b in balances
        }

        ledger_rows = (
            await self._session.execute(
                select(
                    InventoryLedger.warehouse_id,
                    InventoryLedger.sku_id,
                    func.coalesce(func.sum(InventoryLedger.qty_delta_on_hand), 0).label(
                        "sum_on_hand"
                    ),
                    func.coalesce(func.sum(InventoryLedger.qty_delta_reserved), 0).label(
                        "sum_reserved"
                    ),
                )
                .where(InventoryLedger.tenant_id == tenant_id)
                .group_by(InventoryLedger.warehouse_id, InventoryLedger.sku_id)
            )
        ).all()
        ledger_map: dict[tuple[str, str], tuple[int, int]] = {
            (r.warehouse_id, r.sku_id): (int(r.sum_on_hand), int(r.sum_reserved))
            for r in ledger_rows
        }

        all_keys = sorted(set(balance_map.keys()) | set(ledger_map.keys()))
        discrepancies: list[ReconciliationDiscrepancy] = []
        for wh_id, sku_id in all_keys:
            b_oh, b_res = balance_map.get((wh_id, sku_id), (0, 0))
            l_oh, l_res = ledger_map.get((wh_id, sku_id), (0, 0))
            if b_oh != l_oh or b_res != l_res:
                discrepancies.append(
                    ReconciliationDiscrepancy(
                        warehouse_id=wh_id,
                        sku_id=sku_id,
                        balance_on_hand=b_oh,
                        ledger_on_hand=l_oh,
                        balance_reserved=b_res,
                        ledger_reserved=l_res,
                    )
                )

        return ReconciliationReport(
            tenant_id=tenant_id,
            checked_pairs=len(all_keys),
            is_consistent=len(discrepancies) == 0,
            discrepancies=discrepancies,
            checked_at=datetime.now(UTC),
        )

    async def _apply_movement(
        self,
        tenant_id: str,
        req: InventoryMovementRequest,
        event_type: InventoryEventType,
        *,
        auto_commit: bool,
    ) -> StockSnapshotView:
        delta_on_hand, delta_reserved = _compute_deltas(event_type, req.quantity)
        attempts = self._max_retries if auto_commit else 1

        for attempt in range(attempts):
            try:
                return await self._apply_movement_once(
                    tenant_id=tenant_id,
                    req=req,
                    event_type=event_type,
                    delta_on_hand=delta_on_hand,
                    delta_reserved=delta_reserved,
                    auto_commit=auto_commit,
                )
            except OptimisticLockError:
                if not auto_commit or attempt == attempts - 1:
                    raise
                await self._session.rollback()
                self._session.expire_all()
                await asyncio.sleep(random.uniform(0.002, 0.015))
            except OperationalError as exc:
                if not auto_commit or not _is_transient_lock_error(exc) or attempt == attempts - 1:
                    raise
                await self._session.rollback()
                self._session.expire_all()
                await asyncio.sleep(random.uniform(0.005, 0.025))

        raise OptimisticLockError("Exhausted concurrency retries updating inventory balance.")

    async def _apply_movement_once(
        self,
        *,
        tenant_id: str,
        req: InventoryMovementRequest,
        event_type: InventoryEventType,
        delta_on_hand: int,
        delta_reserved: int,
        auto_commit: bool,
    ) -> StockSnapshotView:
        # 1. Idempotency check
        existing_ledger = await self._session.scalar(
            select(InventoryLedger).where(
                InventoryLedger.tenant_id == tenant_id,
                InventoryLedger.idempotency_key == req.idempotency_key,
            )
        )
        if existing_ledger is not None:
            self._verify_idempotent_match(
                existing_ledger,
                req=req,
                event_type=event_type,
                delta_on_hand=delta_on_hand,
                delta_reserved=delta_reserved,
            )
            return await self.get_snapshot(
                tenant_id, warehouse_id=req.warehouse_id, sku_id=req.sku_id
            )

        # 2. Load or initialize balance row (with FOR UPDATE on PostgreSQL)
        balance_stmt = (
            select(InventoryBalance)
            .where(
                InventoryBalance.tenant_id == tenant_id,
                InventoryBalance.warehouse_id == req.warehouse_id,
                InventoryBalance.sku_id == req.sku_id,
            )
            .with_for_update()
        )
        balance = await self._session.scalar(balance_stmt)

        if balance is None:
            if event_type != InventoryEventType.INBOUND:
                raise InsufficientStockError(
                    "No available inventory balance for requested warehouse and SKU.",
                    details={
                        "warehouse_id": req.warehouse_id,
                        "sku_id": req.sku_id,
                        "requested": req.quantity,
                        "available": 0,
                    },
                )
            await self._ensure_warehouse_and_sku(tenant_id, req.warehouse_id, req.sku_id)
            balance = InventoryBalance(
                tenant_id=tenant_id,
                warehouse_id=req.warehouse_id,
                sku_id=req.sku_id,
                on_hand_qty=0,
                reserved_qty=0,
                version=1,
            )
            self._session.add(balance)
            try:
                await self._session.flush()
            except IntegrityError as exc:
                if auto_commit:
                    raise OptimisticLockError("Concurrent balance initialization race.") from exc
                raise

        # 3. Validate domain invariants before issuing conditional atomic UPDATE
        new_on_hand = balance.on_hand_qty + delta_on_hand
        new_reserved = balance.reserved_qty + delta_reserved
        if new_on_hand < 0 or new_reserved < 0 or new_on_hand < new_reserved:
            raise InsufficientStockError(
                f"Insufficient stock for {event_type.value}: requested={req.quantity}, "
                f"on_hand={balance.on_hand_qty}, reserved={balance.reserved_qty}, "
                f"available={balance.available_qty}.",
                details={
                    "event_type": event_type.value,
                    "warehouse_id": req.warehouse_id,
                    "sku_id": req.sku_id,
                    "requested": req.quantity,
                    "on_hand": balance.on_hand_qty,
                    "reserved": balance.reserved_qty,
                    "available": balance.available_qty,
                },
            )

        # 4. Atomic conditional UPDATE (optimistic version + stock guard)
        expected_version = balance.version
        now = utcnow()
        where_clauses = [
            InventoryBalance.id == balance.id,
            InventoryBalance.tenant_id == tenant_id,
            InventoryBalance.version == expected_version,
        ]
        if event_type in {InventoryEventType.RESERVE, InventoryEventType.OUTBOUND_ADJUST}:
            where_clauses.append(
                (InventoryBalance.on_hand_qty - InventoryBalance.reserved_qty) >= req.quantity
            )
        elif event_type == InventoryEventType.RELEASE:
            where_clauses.append(InventoryBalance.reserved_qty >= req.quantity)
        elif event_type == InventoryEventType.COMMIT:
            where_clauses.append(InventoryBalance.reserved_qty >= req.quantity)
            where_clauses.append(InventoryBalance.on_hand_qty >= req.quantity)

        update_stmt = (
            update(InventoryBalance)
            .where(*where_clauses)
            .values(
                on_hand_qty=InventoryBalance.on_hand_qty + delta_on_hand,
                reserved_qty=InventoryBalance.reserved_qty + delta_reserved,
                version=InventoryBalance.version + 1,
                updated_at=now,
            )
        )
        result = cast(CursorResult[Any], await self._session.execute(update_stmt))
        if (result.rowcount or 0) != 1:
            raise OptimisticLockError(
                "Concurrent modification detected on inventory balance; retry required.",
                details={
                    "warehouse_id": req.warehouse_id,
                    "sku_id": req.sku_id,
                    "expected_version": expected_version,
                },
            )

        # 5. Append immutable ledger entry in the exact same transaction
        ledger_entry = InventoryLedger(
            tenant_id=tenant_id,
            warehouse_id=req.warehouse_id,
            sku_id=req.sku_id,
            event_type=event_type.value,
            qty_delta_on_hand=delta_on_hand,
            qty_delta_reserved=delta_reserved,
            balance_on_hand_after=new_on_hand,
            balance_reserved_after=new_reserved,
            reference_type=req.reference_type,
            reference_id=req.reference_id,
            idempotency_key=req.idempotency_key,
            operator=req.operator,
            note=req.note,
            created_at=now,
        )
        self._session.add(ledger_entry)

        try:
            if auto_commit:
                await self._session.commit()
            else:
                await self._session.flush()
        except IntegrityError as exc:
            # Handle race where two identical idempotency keys arrived simultaneously
            if auto_commit:
                await self._session.rollback()
                raced = await self._session.scalar(
                    select(InventoryLedger).where(
                        InventoryLedger.tenant_id == tenant_id,
                        InventoryLedger.idempotency_key == req.idempotency_key,
                    )
                )
                if raced is not None:
                    self._verify_idempotent_match(
                        raced,
                        req=req,
                        event_type=event_type,
                        delta_on_hand=delta_on_hand,
                        delta_reserved=delta_reserved,
                    )
                    return await self.get_snapshot(
                        tenant_id, warehouse_id=req.warehouse_id, sku_id=req.sku_id
                    )
            raise IdempotencyConflictError(
                f"Duplicate idempotency_key '{req.idempotency_key}'."
            ) from exc

        return StockSnapshotView(
            tenant_id=tenant_id,
            warehouse_id=req.warehouse_id,
            sku_id=req.sku_id,
            on_hand_qty=new_on_hand,
            reserved_qty=new_reserved,
            available_qty=new_on_hand - new_reserved,
            version=expected_version + 1,
            updated_at=now,
        )

    async def _ensure_warehouse_and_sku(
        self, tenant_id: str, warehouse_id: str, sku_id: str
    ) -> None:
        wh = await self._session.scalar(
            select(Warehouse.id).where(
                Warehouse.tenant_id == tenant_id, Warehouse.id == warehouse_id
            )
        )
        if wh is None:
            raise NotFoundError(f"Warehouse '{warehouse_id}' not found.")
        sku = await self._session.scalar(
            select(ProductSKU.id).where(ProductSKU.tenant_id == tenant_id, ProductSKU.id == sku_id)
        )
        if sku is None:
            raise NotFoundError(f"SKU '{sku_id}' not found.")

    @staticmethod
    def _verify_idempotent_match(
        existing: InventoryLedger,
        *,
        req: InventoryMovementRequest,
        event_type: InventoryEventType,
        delta_on_hand: int,
        delta_reserved: int,
    ) -> None:
        if (
            existing.warehouse_id != req.warehouse_id
            or existing.sku_id != req.sku_id
            or existing.event_type != event_type.value
            or existing.qty_delta_on_hand != delta_on_hand
            or existing.qty_delta_reserved != delta_reserved
        ):
            raise IdempotencyConflictError(
                f"Idempotency key '{req.idempotency_key}' was already used "
                "with different parameters.",
                details={"idempotency_key": req.idempotency_key},
            )

    @staticmethod
    def _to_snapshot(balance: InventoryBalance) -> StockSnapshotView:
        return StockSnapshotView(
            tenant_id=balance.tenant_id,
            warehouse_id=balance.warehouse_id,
            sku_id=balance.sku_id,
            on_hand_qty=balance.on_hand_qty,
            reserved_qty=balance.reserved_qty,
            available_qty=balance.available_qty,
            version=balance.version,
            updated_at=balance.updated_at,
        )

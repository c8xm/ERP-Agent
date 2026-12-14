"""Tests for immutable double-entry inventory engine, idempotency, and reconciliation."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.core.exceptions import (
    IdempotencyConflictError,
    ImmutableLedgerError,
    InsufficientStockError,
)
from erp_agent.db.models import InventoryBalance, InventoryLedger
from erp_agent.ports.erp import (
    InventoryMovementRequest,
    SKUCreateRequest,
    WarehouseCreateRequest,
)


@pytest.mark.asyncio
async def test_double_entry_inventory_lifecycle_and_idempotency(
    erp: BuiltInERPConnector,
) -> None:
    wh = await erp.create_warehouse(
        "t1", WarehouseCreateRequest(code="SZ-01", name="Shenzhen Main", is_default=True)
    )
    sku = await erp.create_sku(
        "t1",
        SKUCreateRequest(
            sku_code="SKU-100",
            name="Device A",
            list_price=Decimal("500"),
            cost_price=Decimal("200"),
        ),
    )

    # Inbound 20
    s1 = await erp.inbound_stock(
        "t1",
        InventoryMovementRequest(
            warehouse_id=wh.id, sku_id=sku.id, quantity=20, idempotency_key="in-001"
        ),
    )
    assert (s1.on_hand_qty, s1.reserved_qty, s1.available_qty, s1.version) == (20, 0, 20, 2)

    # Idempotent replay with same key & params MUST NOT double-add
    s1_replay = await erp.inbound_stock(
        "t1",
        InventoryMovementRequest(
            warehouse_id=wh.id, sku_id=sku.id, quantity=20, idempotency_key="in-001"
        ),
    )
    assert (s1_replay.on_hand_qty, s1_replay.available_qty) == (20, 20)

    # Reusing same idempotency_key with different qty raises IdempotencyConflictError
    with pytest.raises(IdempotencyConflictError):
        await erp.inbound_stock(
            "t1",
            InventoryMovementRequest(
                warehouse_id=wh.id, sku_id=sku.id, quantity=99, idempotency_key="in-001"
            ),
        )

    # Reserve 8 -> available 12
    s2 = await erp.reserve_stock(
        "t1",
        InventoryMovementRequest(
            warehouse_id=wh.id, sku_id=sku.id, quantity=8, idempotency_key="res-001"
        ),
    )
    assert (s2.on_hand_qty, s2.reserved_qty, s2.available_qty) == (20, 8, 12)

    # Attempt to reserve 13 (> 12 available) fails cleanly
    with pytest.raises(InsufficientStockError):
        await erp.reserve_stock(
            "t1",
            InventoryMovementRequest(
                warehouse_id=wh.id, sku_id=sku.id, quantity=13, idempotency_key="res-002"
            ),
        )

    # Release 3 -> reserved 5, available 15
    s3 = await erp.release_stock(
        "t1",
        InventoryMovementRequest(
            warehouse_id=wh.id, sku_id=sku.id, quantity=3, idempotency_key="rel-001"
        ),
    )
    assert (s3.on_hand_qty, s3.reserved_qty, s3.available_qty) == (20, 5, 15)

    # Commit 5 -> on_hand 15, reserved 0, available 15
    s4 = await erp.commit_stock(
        "t1",
        InventoryMovementRequest(
            warehouse_id=wh.id, sku_id=sku.id, quantity=5, idempotency_key="com-001"
        ),
    )
    assert (s4.on_hand_qty, s4.reserved_qty, s4.available_qty) == (15, 0, 15)

    # Ledger has exactly 4 immutable entries and reconciles 100%
    ledger = await erp.list_inventory_ledger("t1", warehouse_id=wh.id, sku_id=sku.id)
    assert len(ledger) == 4

    report = await erp.reconcile_inventory("t1")
    assert report.is_consistent is True
    assert report.checked_pairs == 1
    assert report.discrepancies == []


@pytest.mark.asyncio
async def test_inventory_ledger_immutability_and_reconciliation_drift_detection(
    erp: BuiltInERPConnector,
    db_session: AsyncSession,
) -> None:
    wh = await erp.create_warehouse("t1", WarehouseCreateRequest(code="W1", name="WH1"))
    sku = await erp.create_sku(
        "t1",
        SKUCreateRequest(
            sku_code="S1", name="Item 1", list_price=Decimal("10"), cost_price=Decimal("5")
        ),
    )
    await erp.inbound_stock(
        "t1",
        InventoryMovementRequest(
            warehouse_id=wh.id, sku_id=sku.id, quantity=10, idempotency_key="in-1"
        ),
    )

    entry = await db_session.scalar(
        select(InventoryLedger).where(InventoryLedger.tenant_id == "t1")
    )
    assert entry is not None

    # ORM-level immutability: UPDATE raises ImmutableLedgerError
    entry.note = "tampered"
    with pytest.raises(ImmutableLedgerError):
        await db_session.flush()
    await db_session.rollback()

    # ORM-level immutability: DELETE raises ImmutableLedgerError
    entry = await db_session.scalar(
        select(InventoryLedger).where(InventoryLedger.tenant_id == "t1")
    )
    assert entry is not None
    await db_session.delete(entry)
    with pytest.raises(ImmutableLedgerError):
        await db_session.flush()
    await db_session.rollback()

    # Simulate direct SQL drift on inventory_balances and verify reconciliation catches it
    await db_session.execute(
        update(InventoryBalance)
        .where(InventoryBalance.tenant_id == "t1", InventoryBalance.sku_id == sku.id)
        .values(on_hand_qty=7)
    )
    await db_session.commit()

    report = await erp.reconcile_inventory("t1")
    assert report.is_consistent is False
    assert len(report.discrepancies) == 1
    d = report.discrepancies[0]
    assert d.balance_on_hand == 7
    assert d.ledger_on_hand == 10

"""50-concurrency anti-overselling stress tests (direct inventory reserve + full order creation).

Each concurrent coroutine runs with its own independent AsyncSession against the
shared database (PostgreSQL 16 via TEST_DATABASE_URL or SQLite WAL file) to prove
genuine database-level concurrency safety with zero overselling and 100% ledger
reconciliation consistency.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.core.exceptions import InsufficientStockError
from erp_agent.ports.erp import (
    CustomerCreateRequest,
    InventoryMovementRequest,
    OrderCreateRequest,
    OrderItemCreateRequest,
    SKUCreateRequest,
    WarehouseCreateRequest,
)


@pytest.mark.asyncio
async def test_50_concurrent_inventory_reserves_zero_oversell(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    tenant_id = "stress_tenant_inv"
    stock_qty = 10
    concurrency = 50

    async with session_factory() as setup_session:
        setup_erp = BuiltInERPConnector(setup_session)
        wh = await setup_erp.create_warehouse(
            tenant_id, WarehouseCreateRequest(code="WH-STRESS", name="Stress Warehouse")
        )
        sku = await setup_erp.create_sku(
            tenant_id,
            SKUCreateRequest(
                sku_code="LIMITED-10",
                name="Limited Edition Handheld",
                list_price=Decimal("1999.00"),
                cost_price=Decimal("900.00"),
            ),
        )
        await setup_erp.inbound_stock(
            tenant_id,
            InventoryMovementRequest(
                warehouse_id=wh.id,
                sku_id=sku.id,
                quantity=stock_qty,
                idempotency_key="stress-init-10",
            ),
        )

    barrier = asyncio.Barrier(concurrency)

    async def _worker(idx: int) -> str:
        await barrier.wait()
        async with session_factory() as worker_session:
            worker_erp = BuiltInERPConnector(worker_session)
            try:
                await worker_erp.reserve_stock(
                    tenant_id,
                    InventoryMovementRequest(
                        warehouse_id=wh.id,
                        sku_id=sku.id,
                        quantity=1,
                        idempotency_key=f"stress-res-{idx}",
                        reference_type="stress_test",
                        reference_id=str(idx),
                    ),
                )
                return "ok"
            except InsufficientStockError:
                return "insufficient"

    results = await asyncio.gather(*(_worker(i) for i in range(concurrency)))

    succeeded = results.count("ok")
    rejected = results.count("insufficient")
    assert succeeded == stock_qty, f"Expected exactly {stock_qty} successes, got {succeeded}"
    assert rejected == concurrency - stock_qty

    async with session_factory() as verify_session:
        verify_erp = BuiltInERPConnector(verify_session)
        snap = await verify_erp.get_stock_snapshot(tenant_id, warehouse_id=wh.id, sku_id=sku.id)
        assert snap.on_hand_qty == stock_qty
        assert snap.reserved_qty == stock_qty
        assert snap.available_qty == 0

        ledger = await verify_erp.list_inventory_ledger(
            tenant_id, warehouse_id=wh.id, sku_id=sku.id, limit=200
        )
        assert len(ledger) == 1 + stock_qty  # 1 inbound + 10 reserves

        report = await verify_erp.reconcile_inventory(tenant_id)
        assert report.is_consistent is True
        assert report.discrepancies == []


@pytest.mark.asyncio
async def test_50_concurrent_order_creations_zero_oversell(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    tenant_id = "stress_tenant_ord"
    stock_qty = 10
    concurrency = 50

    async with session_factory() as setup_session:
        setup_erp = BuiltInERPConnector(setup_session)
        wh = await setup_erp.create_warehouse(
            tenant_id, WarehouseCreateRequest(code="WH-ORD", name="Order Stress Warehouse")
        )
        sku = await setup_erp.create_sku(
            tenant_id,
            SKUCreateRequest(
                sku_code="FLASH-SALE-10",
                name="Flash Sale Unit",
                list_price=Decimal("899.00"),
                cost_price=Decimal("400.00"),
            ),
        )
        customer = await setup_erp.create_customer(
            tenant_id,
            CustomerCreateRequest(customer_code="CUST-FLASH", name="Flash Buyer"),
        )
        await setup_erp.inbound_stock(
            tenant_id,
            InventoryMovementRequest(
                warehouse_id=wh.id,
                sku_id=sku.id,
                quantity=stock_qty,
                idempotency_key="ord-stress-init-10",
            ),
        )

    barrier = asyncio.Barrier(concurrency)

    async def _place_order(idx: int) -> str:
        await barrier.wait()
        async with session_factory() as worker_session:
            worker_erp = BuiltInERPConnector(worker_session)
            try:
                await worker_erp.create_order(
                    tenant_id,
                    OrderCreateRequest(
                        customer_id=customer.id,
                        channel_platform="qq",
                        idempotency_key=f"flash-ord-{idx}",
                        items=[
                            OrderItemCreateRequest(
                                sku_id=sku.id,
                                warehouse_id=wh.id,
                                quantity=1,
                            )
                        ],
                    ),
                )
                return "created"
            except InsufficientStockError:
                return "sold_out"

    results = await asyncio.gather(*(_place_order(i) for i in range(concurrency)))

    assert results.count("created") == stock_qty
    assert results.count("sold_out") == concurrency - stock_qty

    async with session_factory() as verify_session:
        verify_erp = BuiltInERPConnector(verify_session)
        orders = await verify_erp.list_orders(tenant_id, limit=100)
        assert len(orders) == stock_qty

        snap = await verify_erp.get_stock_snapshot(tenant_id, warehouse_id=wh.id, sku_id=sku.id)
        assert snap.on_hand_qty == stock_qty
        assert snap.reserved_qty == stock_qty
        assert snap.available_qty == 0

        report = await verify_erp.reconcile_inventory(tenant_id)
        assert report.is_consistent is True

"""Tests for strict Order FSM, cancellation stock release, and split-package shipments."""

from __future__ import annotations

from decimal import Decimal

import pytest

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.core.exceptions import (
    InvalidOrderTransitionError,
    OverShipmentError,
    ValidationError,
)
from erp_agent.ports.erp import (
    CustomerCreateRequest,
    InventoryMovementRequest,
    OrderCreateRequest,
    OrderItemCreateRequest,
    OrderStatus,
    ShipmentCreateRequest,
    ShipmentItemCreateRequest,
    SKUCreateRequest,
    WarehouseCreateRequest,
)


@pytest.mark.asyncio
async def test_order_fsm_split_package_shipments_with_sn_and_photos(
    erp: BuiltInERPConnector,
) -> None:
    wh = await erp.create_warehouse("t1", WarehouseCreateRequest(code="SZ", name="Shenzhen"))
    sku = await erp.create_sku(
        "t1",
        SKUCreateRequest(
            sku_code="R2-BLK",
            name="KT R2 Black",
            list_price=Decimal("1200"),
            cost_price=Decimal("600"),
        ),
    )
    cust = await erp.create_customer(
        "t1", CustomerCreateRequest(customer_code="C1", name="测试客户")
    )
    await erp.inbound_stock(
        "t1",
        InventoryMovementRequest(
            warehouse_id=wh.id, sku_id=sku.id, quantity=10, idempotency_key="init-10"
        ),
    )

    order = await erp.create_order(
        "t1",
        OrderCreateRequest(
            customer_id=cust.id,
            channel_platform="qq",
            idempotency_key="ord-key-1",
            items=[OrderItemCreateRequest(sku_id=sku.id, warehouse_id=wh.id, quantity=5)],
        ),
    )
    assert order.status == OrderStatus.PENDING_PAYMENT
    assert order.total_amount == Decimal("6000.0000")
    item_id = order.items[0].id

    # Stock is reserved immediately
    snap = await erp.get_stock_snapshot("t1", warehouse_id=wh.id, sku_id=sku.id)
    assert (snap.on_hand_qty, snap.reserved_qty, snap.available_qty) == (10, 5, 5)

    # Illegal transition: cannot jump directly from pending_payment to shipped or ship before paid
    with pytest.raises(InvalidOrderTransitionError):
        await erp.transition_order_status("t1", order.id, OrderStatus.SHIPPED)
    with pytest.raises(InvalidOrderTransitionError):
        await erp.create_shipment(
            "t1",
            order.id,
            ShipmentCreateRequest(
                carrier="SF",
                tracking_number="SF001",
                items=[ShipmentItemCreateRequest(order_item_id=item_id, quantity=2)],
            ),
        )

    # Mark paid
    order = await erp.transition_order_status("t1", order.id, OrderStatus.PAID, reason="Alipay OK")
    assert order.status == OrderStatus.PAID

    # Mismatched SN count rejected
    with pytest.raises(ValidationError):
        await erp.create_shipment(
            "t1",
            order.id,
            ShipmentCreateRequest(
                carrier="SF",
                tracking_number="SF-BAD",
                items=[
                    ShipmentItemCreateRequest(
                        order_item_id=item_id,
                        quantity=2,
                        serial_numbers=["SN001"],  # expects 2!
                    )
                ],
            ),
        )

    # Package 1: Split-ship 2 units with SNs and MinIO packing photos
    shp1 = await erp.create_shipment(
        "t1",
        order.id,
        ShipmentCreateRequest(
            carrier="SF-Express",
            tracking_number="SF1000001",
            package_no=1,
            weight_kg=Decimal("1.450"),
            packing_photo_urls=[
                "s3://erp-packing-photos/t1/pkg1-open.jpg",
                "s3://erp-packing-photos/t1/pkg1-sealed.jpg",
            ],
            items=[
                ShipmentItemCreateRequest(
                    order_item_id=item_id,
                    quantity=2,
                    serial_numbers=["SN-R2-001", "SN-R2-002"],
                )
            ],
        ),
    )
    assert shp1.package_no == 1
    assert len(shp1.packing_photo_urls) == 2
    assert shp1.items[0].serial_numbers == ["SN-R2-001", "SN-R2-002"]

    order_mid = await erp.get_order("t1", order.id)
    assert order_mid.status == OrderStatus.PARTIALLY_SHIPPED
    assert order_mid.items[0].shipped_qty == 2
    assert order_mid.items[0].remaining_qty == 3

    # Stock committed for 2 units: on_hand=8, reserved=3, available=5
    snap_mid = await erp.get_stock_snapshot("t1", warehouse_id=wh.id, sku_id=sku.id)
    assert (snap_mid.on_hand_qty, snap_mid.reserved_qty, snap_mid.available_qty) == (8, 3, 5)

    # Attempt to overship 4 (only 3 remaining) -> OverShipmentError
    with pytest.raises(OverShipmentError):
        await erp.create_shipment(
            "t1",
            order.id,
            ShipmentCreateRequest(
                carrier="SF-Express",
                tracking_number="SF-OVER",
                package_no=2,
                items=[ShipmentItemCreateRequest(order_item_id=item_id, quantity=4)],
            ),
        )

    # Package 2: Ship remaining 3 units -> order auto-transitions to SHIPPED
    await erp.create_shipment(
        "t1",
        order.id,
        ShipmentCreateRequest(
            carrier="JD-Logistics",
            tracking_number="JD2000002",
            package_no=2,
            packing_photo_urls=["s3://erp-packing-photos/t1/pkg2.jpg"],
            items=[
                ShipmentItemCreateRequest(
                    order_item_id=item_id,
                    quantity=3,
                    serial_numbers=["SN-R2-003", "SN-R2-004", "SN-R2-005"],
                )
            ],
        ),
    )

    order_done = await erp.get_order("t1", order.id)
    assert order_done.status == OrderStatus.SHIPPED
    assert len(order_done.shipments) == 2
    assert order_done.items[0].remaining_qty == 0

    snap_done = await erp.get_stock_snapshot("t1", warehouse_id=wh.id, sku_id=sku.id)
    assert (snap_done.on_hand_qty, snap_done.reserved_qty, snap_done.available_qty) == (5, 0, 5)

    # Reconcile ledger vs balances
    report = await erp.reconcile_inventory("t1")
    assert report.is_consistent is True


@pytest.mark.asyncio
async def test_order_cancellation_releases_reserved_stock(erp: BuiltInERPConnector) -> None:
    wh = await erp.create_warehouse("t1", WarehouseCreateRequest(code="W1", name="WH1"))
    sku = await erp.create_sku(
        "t1",
        SKUCreateRequest(
            sku_code="S1", name="Item", list_price=Decimal("100"), cost_price=Decimal("40")
        ),
    )
    cust = await erp.create_customer("t1", CustomerCreateRequest(customer_code="C1", name="Buyer"))
    await erp.inbound_stock(
        "t1",
        InventoryMovementRequest(
            warehouse_id=wh.id, sku_id=sku.id, quantity=10, idempotency_key="in-10"
        ),
    )

    order = await erp.create_order(
        "t1",
        OrderCreateRequest(
            customer_id=cust.id,
            idempotency_key="ord-cancel-1",
            items=[OrderItemCreateRequest(sku_id=sku.id, warehouse_id=wh.id, quantity=4)],
        ),
    )
    snap_reserved = await erp.get_stock_snapshot("t1", warehouse_id=wh.id, sku_id=sku.id)
    assert (snap_reserved.reserved_qty, snap_reserved.available_qty) == (4, 6)

    cancelled = await erp.transition_order_status(
        "t1", order.id, OrderStatus.CANCELLED, reason="Customer cancelled"
    )
    assert cancelled.status == OrderStatus.CANCELLED

    snap_released = await erp.get_stock_snapshot("t1", warehouse_id=wh.id, sku_id=sku.id)
    assert (snap_released.on_hand_qty, snap_released.reserved_qty, snap_released.available_qty) == (
        10,
        0,
        10,
    )

    # Terminal state: cancelled cannot transition to paid
    with pytest.raises(InvalidOrderTransitionError):
        await erp.transition_order_status("t1", order.id, OrderStatus.PAID)

    report = await erp.reconcile_inventory("t1")
    assert report.is_consistent is True

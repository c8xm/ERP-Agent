"""Order state machine and split-package shipment service."""

from __future__ import annotations

import asyncio
import random
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from erp_agent.adapters.erp.builtin.customer_service import CustomerService
from erp_agent.adapters.erp.builtin.inventory_engine import (
    InventoryEngine,
    _is_transient_lock_error,
)
from erp_agent.core.exceptions import (
    ConflictError,
    InvalidOrderTransitionError,
    NotFoundError,
    OptimisticLockError,
    OverShipmentError,
    ValidationError,
)
from erp_agent.db.models import (
    Order,
    OrderItem,
    OrderShipment,
    OrderShipmentItem,
    ProductSKU,
)
from erp_agent.ports.erp import (
    ALLOWED_ORDER_TRANSITIONS,
    InventoryMovementRequest,
    OrderCreateRequest,
    OrderDetailView,
    OrderItemView,
    OrderStatus,
    ShipmentCreateRequest,
    ShipmentDetailView,
    ShipmentItemView,
)


def _generate_order_no() -> str:
    return f"ORD-{uuid4().hex[:12].upper()}"


def _generate_shipment_no() -> str:
    return f"SHP-{uuid4().hex[:12].upper()}"


class OrderService:
    def __init__(
        self,
        session: AsyncSession,
        customer_service: CustomerService,
        inventory_engine: InventoryEngine,
        *,
        max_retries: int = 25,
    ) -> None:
        self._session = session
        self._customers = customer_service
        self._inventory = inventory_engine
        self._max_retries = max_retries

    async def create_order(self, tenant_id: str, req: OrderCreateRequest) -> OrderDetailView:
        for attempt in range(self._max_retries):
            try:
                return await self._create_order_once(tenant_id, req)
            except OptimisticLockError:
                if attempt == self._max_retries - 1:
                    raise
                await self._session.rollback()
                self._session.expire_all()
                await asyncio.sleep(random.uniform(0.002, 0.015))
            except OperationalError as exc:
                if not _is_transient_lock_error(exc) or attempt == self._max_retries - 1:
                    raise
                await self._session.rollback()
                self._session.expire_all()
                await asyncio.sleep(random.uniform(0.005, 0.025))

        raise OptimisticLockError("Exhausted concurrency retries creating order.")

    async def _create_order_once(self, tenant_id: str, req: OrderCreateRequest) -> OrderDetailView:
        # 1. Idempotency check
        existing = await self._session.scalar(
            select(Order).where(
                Order.tenant_id == tenant_id,
                Order.idempotency_key == req.idempotency_key,
            )
        )
        if existing is not None:
            return self._to_order_view(existing)

        order_no = req.order_no.strip() if req.order_no else _generate_order_no()

        # 2. Price items and build order lines (without leaking SKU cost_price)
        order_items: list[OrderItem] = []
        total_amount = Decimal("0")
        currency = "CNY"

        for idx, item_req in enumerate(req.items):
            resolved = await self._customers.resolve_customer_price(
                tenant_id,
                customer_id=req.customer_id,
                sku_id=item_req.sku_id,
                quantity=item_req.quantity,
            )
            sku_name = await self._session.scalar(
                select(ProductSKU.name).where(
                    ProductSKU.tenant_id == tenant_id,
                    ProductSKU.id == item_req.sku_id,
                )
            )
            if sku_name is None:
                raise NotFoundError(f"SKU '{item_req.sku_id}' not found.")

            if item_req.override_unit_price is not None:
                unit_price = item_req.override_unit_price
                price_source = "override"
            else:
                unit_price = resolved.unit_price
                price_source = resolved.price_source

            currency = resolved.currency
            line_total = (unit_price * Decimal(item_req.quantity)).quantize(Decimal("0.0001"))
            total_amount += line_total

            # Reserve stock atomically inside the same DB transaction
            await self._inventory.reserve(
                tenant_id,
                InventoryMovementRequest(
                    warehouse_id=item_req.warehouse_id,
                    sku_id=item_req.sku_id,
                    quantity=item_req.quantity,
                    idempotency_key=f"order:{req.idempotency_key}:reserve:{idx}",
                    reference_type="order",
                    reference_id=order_no,
                    operator="order_service",
                    note=f"Reserve stock for order {order_no}",
                ),
                auto_commit=False,
            )

            order_items.append(
                OrderItem(
                    tenant_id=tenant_id,
                    sku_id=item_req.sku_id,
                    sku_code=resolved.sku_code,
                    sku_name=sku_name,
                    warehouse_id=item_req.warehouse_id,
                    ordered_qty=item_req.quantity,
                    shipped_qty=0,
                    unit_price=unit_price,
                    price_source=price_source,
                    line_total=line_total,
                )
            )

        order = Order(
            tenant_id=tenant_id,
            order_no=order_no,
            customer_id=req.customer_id,
            status=OrderStatus.PENDING_PAYMENT.value,
            channel_platform=req.channel_platform.strip().lower(),
            external_order_ref=req.external_order_ref,
            currency=currency,
            total_amount=total_amount.quantize(Decimal("0.0001")),
            shipping_address=req.shipping_address,
            notes=req.notes,
            idempotency_key=req.idempotency_key,
            items=order_items,
        )
        self._session.add(order)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                f"Order conflict for order_no '{order_no}' or "
                f"idempotency_key '{req.idempotency_key}'."
            ) from exc

        return await self.get_order(tenant_id, order.id)

    async def get_order(self, tenant_id: str, order_id: str) -> OrderDetailView:
        stmt = (
            select(Order)
            .where(Order.tenant_id == tenant_id, Order.id == order_id)
            .options(
                selectinload(Order.items),
                selectinload(Order.shipments).selectinload(OrderShipment.items),
            )
            .execution_options(populate_existing=True)
        )
        order = await self._session.scalar(stmt)
        if order is None:
            raise NotFoundError(f"Order '{order_id}' not found.")
        return self._to_order_view(order)

    async def list_orders(
        self,
        tenant_id: str,
        *,
        customer_id: str | None = None,
        status: OrderStatus | None = None,
        limit: int = 50,
    ) -> list[OrderDetailView]:
        stmt = (
            select(Order)
            .where(Order.tenant_id == tenant_id)
            .options(
                selectinload(Order.items),
                selectinload(Order.shipments).selectinload(OrderShipment.items),
            )
            .execution_options(populate_existing=True)
        )
        if customer_id:
            stmt = stmt.where(Order.customer_id == customer_id)
        if status:
            stmt = stmt.where(Order.status == status.value)
        stmt = stmt.order_by(Order.created_at.desc()).limit(limit)
        orders = (await self._session.scalars(stmt)).all()
        return [self._to_order_view(o) for o in orders]

    async def transition_order_status(
        self,
        tenant_id: str,
        order_id: str,
        target_status: OrderStatus,
        *,
        reason: str | None = None,
    ) -> OrderDetailView:
        order = await self._session.scalar(
            select(Order).where(Order.tenant_id == tenant_id, Order.id == order_id)
        )
        if order is None:
            raise NotFoundError(f"Order '{order_id}' not found.")

        current = OrderStatus(order.status)
        allowed = ALLOWED_ORDER_TRANSITIONS[current]
        if target_status not in allowed:
            raise InvalidOrderTransitionError(
                f"Invalid order transition from '{current.value}' to '{target_status.value}'.",
                details={
                    "order_id": order_id,
                    "current_status": current.value,
                    "target_status": target_status.value,
                    "allowed_targets": sorted(s.value for s in allowed),
                },
            )

        # Release unshipped reserved stock automatically on cancellation
        if target_status == OrderStatus.CANCELLED:
            for item in order.items:
                unshipped = item.ordered_qty - item.shipped_qty
                if unshipped > 0:
                    await self._inventory.release(
                        tenant_id,
                        InventoryMovementRequest(
                            warehouse_id=item.warehouse_id,
                            sku_id=item.sku_id,
                            quantity=unshipped,
                            idempotency_key=f"order:{order.id}:cancel-release:{item.id}",
                            reference_type="order_cancel",
                            reference_id=order.id,
                            operator="order_service",
                            note=reason or f"Cancel order {order.order_no}",
                        ),
                        auto_commit=False,
                    )

        order.status = target_status.value
        if reason:
            tag = f"[{target_status.value}] {reason}"
            order.notes = f"{order.notes}\n{tag}".strip() if order.notes else tag

        await self._session.commit()
        return await self.get_order(tenant_id, order.id)

    async def create_shipment(
        self,
        tenant_id: str,
        order_id: str,
        req: ShipmentCreateRequest,
    ) -> ShipmentDetailView:
        order = await self._session.scalar(
            select(Order).where(Order.tenant_id == tenant_id, Order.id == order_id)
        )
        if order is None:
            raise NotFoundError(f"Order '{order_id}' not found.")

        current = OrderStatus(order.status)
        if current not in {OrderStatus.PAID, OrderStatus.PARTIALLY_SHIPPED}:
            raise InvalidOrderTransitionError(
                f"Cannot ship order in status '{current.value}'; "
                "must be 'paid' or 'partially_shipped'.",
                details={"order_id": order_id, "current_status": current.value},
            )

        shipment_no = req.shipment_no.strip() if req.shipment_no else _generate_shipment_no()
        item_by_id = {item.id: item for item in order.items}
        shipment_items: list[OrderShipmentItem] = []

        for req_item in req.items:
            order_item = item_by_id.get(req_item.order_item_id)
            if order_item is None:
                raise NotFoundError(
                    f"Order item '{req_item.order_item_id}' does not belong to order '{order_id}'."
                )

            remaining = order_item.ordered_qty - order_item.shipped_qty
            if req_item.quantity > remaining:
                raise OverShipmentError(
                    f"Cannot ship {req_item.quantity} of SKU '{order_item.sku_code}'; "
                    f"only {remaining} remaining unshipped.",
                    details={
                        "order_item_id": order_item.id,
                        "requested_qty": req_item.quantity,
                        "remaining_qty": remaining,
                    },
                )

            if req_item.serial_numbers and len(req_item.serial_numbers) != req_item.quantity:
                raise ValidationError(
                    "When serial_numbers are provided, count must exactly match shipped quantity.",
                    details={
                        "order_item_id": order_item.id,
                        "quantity": req_item.quantity,
                        "serial_numbers_count": len(req_item.serial_numbers),
                    },
                )

            # Commit reserved stock (decreases both on_hand_qty and reserved_qty)
            await self._inventory.commit(
                tenant_id,
                InventoryMovementRequest(
                    warehouse_id=order_item.warehouse_id,
                    sku_id=order_item.sku_id,
                    quantity=req_item.quantity,
                    idempotency_key=f"shipment:{shipment_no}:commit:{order_item.id}",
                    reference_type="shipment",
                    reference_id=shipment_no,
                    operator=req.operator,
                    note=f"Ship {req.carrier}:{req.tracking_number} pkg#{req.package_no}",
                ),
                auto_commit=False,
            )

            order_item.shipped_qty += req_item.quantity
            shipment_items.append(
                OrderShipmentItem(
                    tenant_id=tenant_id,
                    order_item_id=order_item.id,
                    sku_id=order_item.sku_id,
                    warehouse_id=order_item.warehouse_id,
                    quantity=req_item.quantity,
                    serial_numbers=req_item.serial_numbers,
                )
            )

        shipment = OrderShipment(
            tenant_id=tenant_id,
            order_id=order.id,
            shipment_no=shipment_no,
            carrier=req.carrier.strip(),
            tracking_number=req.tracking_number.strip(),
            package_no=req.package_no,
            weight_kg=req.weight_kg,
            packing_photo_urls=req.packing_photo_urls,
            notes=req.notes,
            operator=req.operator,
            items=shipment_items,
        )
        order.shipments.append(shipment)
        self._session.add(shipment)

        # Advance order state machine based on cumulative line fulfillment
        all_shipped = all(item.shipped_qty == item.ordered_qty for item in order.items)
        order.status = (
            OrderStatus.SHIPPED.value if all_shipped else OrderStatus.PARTIALLY_SHIPPED.value
        )

        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(f"Shipment number '{shipment_no}' already exists.") from exc

        await self._session.refresh(shipment)
        return self._to_shipment_view(shipment)

    @classmethod
    def _to_shipment_view(cls, shipment: OrderShipment) -> ShipmentDetailView:
        return ShipmentDetailView(
            id=shipment.id,
            tenant_id=shipment.tenant_id,
            order_id=shipment.order_id,
            shipment_no=shipment.shipment_no,
            carrier=shipment.carrier,
            tracking_number=shipment.tracking_number,
            package_no=shipment.package_no,
            weight_kg=shipment.weight_kg,
            packing_photo_urls=list(shipment.packing_photo_urls or []),
            notes=shipment.notes,
            shipped_at=shipment.shipped_at,
            items=[
                ShipmentItemView(
                    id=si.id,
                    order_item_id=si.order_item_id,
                    sku_id=si.sku_id,
                    warehouse_id=si.warehouse_id,
                    quantity=si.quantity,
                    serial_numbers=list(si.serial_numbers or []),
                )
                for si in shipment.items
            ],
        )

    @classmethod
    def _to_order_view(cls, order: Order) -> OrderDetailView:
        return OrderDetailView(
            id=order.id,
            tenant_id=order.tenant_id,
            order_no=order.order_no,
            customer_id=order.customer_id,
            status=OrderStatus(order.status),
            channel_platform=order.channel_platform,
            external_order_ref=order.external_order_ref,
            currency=order.currency,
            total_amount=order.total_amount,
            shipping_address=dict(order.shipping_address or {}),
            notes=order.notes,
            items=[
                OrderItemView(
                    id=i.id,
                    sku_id=i.sku_id,
                    sku_code=i.sku_code,
                    sku_name=i.sku_name,
                    warehouse_id=i.warehouse_id,
                    ordered_qty=i.ordered_qty,
                    shipped_qty=i.shipped_qty,
                    remaining_qty=i.ordered_qty - i.shipped_qty,
                    unit_price=i.unit_price,
                    price_source=i.price_source,
                    line_total=i.line_total,
                )
                for i in order.items
            ],
            shipments=[cls._to_shipment_view(s) for s in order.shipments],
            created_at=order.created_at,
            updated_at=order.updated_at,
        )

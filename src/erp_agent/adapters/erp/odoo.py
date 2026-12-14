"""Odoo JSON-RPC external ERP connector implementing `BaseERPConnector`.

Demonstrates zero-refactor multi-ERP pluggability:
- Public SKU queries explicitly project ONLY non-cost Odoo fields (never `standard_price`).
- Translates Odoo `product.product`, `res.partner`, `stock.warehouse`, `stock.quant`,
  and `sale.order` into canonical ERP-Agent DTOs.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from erp_agent.core.exceptions import ConflictError, NotFoundError
from erp_agent.ports.erp import (
    BaseERPConnector,
    CustomerCreateRequest,
    CustomerIdentityBindRequest,
    CustomerIdentityView,
    CustomerProfileView,
    ERPProviderInfo,
    InternalSKUView,
    InventoryLedgerEntryView,
    InventoryMovementRequest,
    OrderCreateRequest,
    OrderDetailView,
    OrderItemView,
    OrderStatus,
    PriceAgreementCreateRequest,
    PriceAgreementView,
    PublicSKUView,
    ReconciliationReport,
    ResolvedPriceView,
    ShipmentCreateRequest,
    ShipmentDetailView,
    SKUCreateRequest,
    StockSnapshotView,
    WarehouseCreateRequest,
    WarehouseView,
)
from erp_agent.ports.registry import erp_registry

ODOO_ERP_INFO = ERPProviderInfo(
    provider_key="odoo",
    display_name="Odoo External ERP (JSON-RPC)",
    supports_write=True,
    supports_split_shipments=False,
    supports_reconciliation=False,
)

# Public fields explicitly exclude Odoo's `standard_price` (cost_price)
_ODOO_PUBLIC_SKU_FIELDS = [
    "id",
    "default_code",
    "name",
    "list_price",
    "active",
]
_ODOO_INTERNAL_SKU_FIELDS = [*_ODOO_PUBLIC_SKU_FIELDS, "standard_price"]

RPCCaller = Callable[[str, str, list[Any], dict[str, Any]], Awaitable[Any]]


class OdooERPConnector(BaseERPConnector):
    """External Odoo connector over JSON-RPC 2.0 `object.execute_kw`."""

    provider_info = ODOO_ERP_INFO

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:8069",
        db: str = "odoo",
        uid: int = 2,
        api_key: str = "",
        rpc_caller: RPCCaller | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._db = db
        self._uid = uid
        self._api_key = api_key
        self._rpc_caller = rpc_caller
        self._timeout_seconds = timeout_seconds

    async def _execute_kw(
        self,
        model: str,
        method: str,
        args: list[Any],
        kwargs: dict[str, Any] | None = None,
    ) -> Any:
        kw = kwargs or {}
        if self._rpc_caller is not None:
            return await self._rpc_caller(model, method, args, kw)

        payload = {
            "jsonrpc": "2.0",
            "method": "call",
            "params": {
                "service": "object",
                "method": "execute_kw",
                "args": [self._db, self._uid, self._api_key, model, method, args, kw],
            },
            "id": 1,
        }
        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            resp = await client.post(f"{self._base_url}/jsonrpc", json=payload)
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                raise ConflictError(f"Odoo JSON-RPC error: {data['error']}")
            return data.get("result")

    async def create_warehouse(self, tenant_id: str, req: WarehouseCreateRequest) -> WarehouseView:
        wid = await self._execute_kw(
            "stock.warehouse",
            "create",
            [{"code": req.code, "name": req.name}],
        )
        return WarehouseView(
            id=str(wid),
            tenant_id=tenant_id,
            code=req.code,
            name=req.name,
            location=req.location,
            is_default=req.is_default,
            is_active=True,
            created_at=datetime.now(UTC),
        )

    async def list_warehouses(self, tenant_id: str) -> list[WarehouseView]:
        rows = await self._execute_kw(
            "stock.warehouse",
            "search_read",
            [[]],
            {"fields": ["id", "code", "name", "active"]},
        )
        now = datetime.now(UTC)
        return [
            WarehouseView(
                id=str(r["id"]),
                tenant_id=tenant_id,
                code=str(r.get("code") or r["id"]),
                name=str(r["name"]),
                is_default=idx == 0,
                is_active=bool(r.get("active", True)),
                created_at=now,
            )
            for idx, r in enumerate(rows or [])
        ]

    async def create_sku(self, tenant_id: str, req: SKUCreateRequest) -> InternalSKUView:
        pid = await self._execute_kw(
            "product.product",
            "create",
            [
                {
                    "default_code": req.sku_code,
                    "name": req.name,
                    "list_price": float(req.list_price),
                    "standard_price": float(req.cost_price),
                }
            ],
        )
        now = datetime.now(UTC)
        return InternalSKUView(
            id=str(pid),
            tenant_id=tenant_id,
            sku_code=req.sku_code,
            name=req.name,
            unit=req.unit,
            list_price=req.list_price,
            cost_price=req.cost_price,
            currency=req.currency,
            is_active=True,
            created_at=now,
            updated_at=now,
        )

    async def get_public_sku(self, tenant_id: str, sku_id: str) -> PublicSKUView:
        rows = await self._execute_kw(
            "product.product",
            "search_read",
            [[["id", "=", int(sku_id)]]],
            {"fields": _ODOO_PUBLIC_SKU_FIELDS, "limit": 1},
        )
        if not rows:
            raise NotFoundError(f"Odoo SKU '{sku_id}' not found.")
        return self._map_public_sku(tenant_id, rows[0])

    async def list_public_skus(
        self, tenant_id: str, *, search: str | None = None, active_only: bool = True
    ) -> list[PublicSKUView]:
        domain: list[Any] = []
        if active_only:
            domain.append(["active", "=", True])
        if search:
            domain.extend(["|", ["default_code", "ilike", search], ["name", "ilike", search]])
        rows = await self._execute_kw(
            "product.product",
            "search_read",
            [domain],
            {"fields": _ODOO_PUBLIC_SKU_FIELDS, "limit": 50},
        )
        return [self._map_public_sku(tenant_id, r) for r in (rows or [])]

    async def get_internal_sku(self, tenant_id: str, sku_id: str) -> InternalSKUView:
        rows = await self._execute_kw(
            "product.product",
            "search_read",
            [[["id", "=", int(sku_id)]]],
            {"fields": _ODOO_INTERNAL_SKU_FIELDS, "limit": 1},
        )
        if not rows:
            raise NotFoundError(f"Odoo SKU '{sku_id}' not found.")
        r = rows[0]
        now = datetime.now(UTC)
        return InternalSKUView(
            id=str(r["id"]),
            tenant_id=tenant_id,
            sku_code=str(r.get("default_code") or f"ODOO-{r['id']}"),
            name=str(r["name"]),
            unit="pcs",
            list_price=Decimal(str(r.get("list_price", 0))),
            cost_price=Decimal(str(r.get("standard_price", 0))),
            currency="CNY",
            is_active=bool(r.get("active", True)),
            created_at=now,
            updated_at=now,
        )

    async def create_customer(
        self, tenant_id: str, req: CustomerCreateRequest
    ) -> CustomerProfileView:
        cid = await self._execute_kw(
            "res.partner",
            "create",
            [{"ref": req.customer_code, "name": req.name, "phone": req.phone, "email": req.email}],
        )
        now = datetime.now(UTC)
        return CustomerProfileView(
            id=str(cid),
            tenant_id=tenant_id,
            customer_code=req.customer_code,
            name=req.name,
            tier=req.tier,
            tier_discount_rate=req.tier_discount_rate,
            phone=req.phone,
            email=req.email,
            created_at=now,
            updated_at=now,
        )

    async def get_customer(self, tenant_id: str, customer_id: str) -> CustomerProfileView:
        rows = await self._execute_kw(
            "res.partner",
            "search_read",
            [[["id", "=", int(customer_id)]]],
            {"fields": ["id", "ref", "name", "phone", "email"], "limit": 1},
        )
        if not rows:
            raise NotFoundError(f"Odoo partner '{customer_id}' not found.")
        return self._map_customer(tenant_id, rows[0])

    async def bind_customer_identity(
        self, tenant_id: str, customer_id: str, req: CustomerIdentityBindRequest
    ) -> CustomerIdentityView:
        tag = f"{req.platform}:{req.external_user_id}"
        await self._execute_kw(
            "res.partner",
            "write",
            [[int(customer_id)], {"comment": tag}],
        )
        return CustomerIdentityView(
            id=f"odoo-id:{customer_id}:{tag}",
            tenant_id=tenant_id,
            customer_id=customer_id,
            platform=req.platform,
            external_user_id=req.external_user_id,
            is_verified=req.is_verified,
            created_at=datetime.now(UTC),
        )

    async def resolve_customer_by_identity(
        self, tenant_id: str, *, platform: str, external_user_id: str
    ) -> CustomerProfileView:
        tag = f"{platform}:{external_user_id}"
        rows = await self._execute_kw(
            "res.partner",
            "search_read",
            [[["comment", "ilike", tag]]],
            {"fields": ["id", "ref", "name", "phone", "email"], "limit": 1},
        )
        if not rows:
            raise NotFoundError(f"No Odoo partner bound to {tag}.")
        return self._map_customer(tenant_id, rows[0])

    async def create_price_agreement(
        self, tenant_id: str, customer_id: str, req: PriceAgreementCreateRequest
    ) -> PriceAgreementView:
        raise ConflictError(
            "Manage Odoo pricelists natively in Odoo; agreement writes are disabled on connector."
        )

    async def resolve_customer_price(
        self,
        tenant_id: str,
        *,
        customer_id: str,
        sku_id: str,
        quantity: int = 1,
        at_time: datetime | None = None,
    ) -> ResolvedPriceView:
        del at_time
        sku = await self.get_public_sku(tenant_id, sku_id)
        total = (sku.list_price * Decimal(quantity)).quantize(Decimal("0.0001"))
        return ResolvedPriceView(
            tenant_id=tenant_id,
            customer_id=customer_id,
            sku_id=sku.id,
            sku_code=sku.sku_code,
            quantity=quantity,
            unit_price=sku.list_price,
            line_total=total,
            currency=sku.currency,
            price_source="list",
            list_price=sku.list_price,
        )

    async def inbound_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView:
        raise ConflictError("Direct stock inbound must be processed via Odoo stock.picking.")

    async def reserve_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView:
        raise ConflictError("Direct stock reservation is managed by Odoo sale.order confirmation.")

    async def release_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView:
        raise ConflictError("Direct stock release is managed by Odoo stock.picking cancellation.")

    async def commit_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView:
        raise ConflictError("Direct stock commit is managed by Odoo delivery validation.")

    async def get_stock_snapshot(
        self, tenant_id: str, *, warehouse_id: str, sku_id: str
    ) -> StockSnapshotView:
        rows = await self._execute_kw(
            "stock.quant",
            "search_read",
            [[["product_id", "=", int(sku_id)]]],
            {"fields": ["quantity", "reserved_quantity"]},
        )
        on_hand = sum(int(r.get("quantity", 0)) for r in (rows or []))
        reserved = sum(int(r.get("reserved_quantity", 0)) for r in (rows or []))
        return StockSnapshotView(
            tenant_id=tenant_id,
            warehouse_id=warehouse_id,
            sku_id=sku_id,
            on_hand_qty=on_hand,
            reserved_qty=reserved,
            available_qty=max(0, on_hand - reserved),
            version=1,
            updated_at=datetime.now(UTC),
        )

    async def list_inventory_ledger(
        self,
        tenant_id: str,
        *,
        warehouse_id: str | None = None,
        sku_id: str | None = None,
        limit: int = 100,
    ) -> list[InventoryLedgerEntryView]:
        del tenant_id, warehouse_id, sku_id, limit
        return []

    async def reconcile_inventory(self, tenant_id: str) -> ReconciliationReport:
        return ReconciliationReport(
            tenant_id=tenant_id,
            checked_pairs=0,
            is_consistent=True,
            discrepancies=[],
            checked_at=datetime.now(UTC),
        )

    async def create_order(self, tenant_id: str, req: OrderCreateRequest) -> OrderDetailView:
        lines = [
            (0, 0, {"product_id": int(i.sku_id), "product_uom_qty": i.quantity}) for i in req.items
        ]
        oid = await self._execute_kw(
            "sale.order",
            "create",
            [{"partner_id": int(req.customer_id), "order_line": lines}],
        )
        return await self.get_order(tenant_id, str(oid))

    async def get_order(self, tenant_id: str, order_id: str) -> OrderDetailView:
        rows = await self._execute_kw(
            "sale.order",
            "search_read",
            [[["id", "=", int(order_id)]]],
            {"fields": ["id", "name", "partner_id", "state", "amount_total"], "limit": 1},
        )
        if not rows:
            raise NotFoundError(f"Odoo sale.order '{order_id}' not found.")
        return self._map_order(tenant_id, rows[0])

    async def list_orders(
        self,
        tenant_id: str,
        *,
        customer_id: str | None = None,
        status: OrderStatus | None = None,
        limit: int = 50,
    ) -> list[OrderDetailView]:
        del status
        domain: list[Any] = []
        if customer_id:
            domain.append(["partner_id", "=", int(customer_id)])
        rows = await self._execute_kw(
            "sale.order",
            "search_read",
            [domain],
            {"fields": ["id", "name", "partner_id", "state", "amount_total"], "limit": limit},
        )
        return [self._map_order(tenant_id, r) for r in (rows or [])]

    async def transition_order_status(
        self,
        tenant_id: str,
        order_id: str,
        target_status: OrderStatus,
        *,
        reason: str | None = None,
    ) -> OrderDetailView:
        del reason
        if target_status == OrderStatus.PAID:
            await self._execute_kw("sale.order", "action_confirm", [[int(order_id)]])
        elif target_status == OrderStatus.CANCELLED:
            await self._execute_kw("sale.order", "action_cancel", [[int(order_id)]])
        return await self.get_order(tenant_id, order_id)

    async def create_shipment(
        self, tenant_id: str, order_id: str, req: ShipmentCreateRequest
    ) -> ShipmentDetailView:
        raise ConflictError("Split shipments are managed natively in Odoo stock.picking.")

    @staticmethod
    def _map_public_sku(tenant_id: str, r: dict[str, Any]) -> PublicSKUView:
        now = datetime.now(UTC)
        return PublicSKUView(
            id=str(r["id"]),
            tenant_id=tenant_id,
            sku_code=str(r.get("default_code") or f"ODOO-{r['id']}"),
            name=str(r["name"]),
            unit="pcs",
            list_price=Decimal(str(r.get("list_price", 0))),
            currency="CNY",
            is_active=bool(r.get("active", True)),
            created_at=now,
            updated_at=now,
        )

    @staticmethod
    def _map_customer(tenant_id: str, r: dict[str, Any]) -> CustomerProfileView:
        now = datetime.now(UTC)
        return CustomerProfileView(
            id=str(r["id"]),
            tenant_id=tenant_id,
            customer_code=str(r.get("ref") or f"ODOO-P{r['id']}"),
            name=str(r["name"]),
            tier="standard",
            tier_discount_rate=Decimal("1.0000"),
            phone=r.get("phone") or None,
            email=r.get("email") or None,
            created_at=now,
            updated_at=now,
        )

    @staticmethod
    def _map_order(tenant_id: str, r: dict[str, Any]) -> OrderDetailView:
        now = datetime.now(UTC)
        state_map = {
            "draft": OrderStatus.DRAFT,
            "sent": OrderStatus.PENDING_PAYMENT,
            "sale": OrderStatus.PAID,
            "done": OrderStatus.COMPLETED,
            "cancel": OrderStatus.CANCELLED,
        }
        partner = r.get("partner_id")
        partner_id = str(partner[0]) if isinstance(partner, list) and partner else str(partner or 0)
        return OrderDetailView(
            id=str(r["id"]),
            tenant_id=tenant_id,
            order_no=str(r["name"]),
            customer_id=partner_id,
            status=state_map.get(str(r.get("state", "draft")), OrderStatus.DRAFT),
            channel_platform="odoo",
            currency="CNY",
            total_amount=Decimal(str(r.get("amount_total", 0))),
            items=[
                OrderItemView(
                    id=f"odoo-line-{r['id']}",
                    sku_id="0",
                    sku_code="ODOO",
                    sku_name=str(r["name"]),
                    warehouse_id="1",
                    ordered_qty=1,
                    shipped_qty=0,
                    remaining_qty=1,
                    unit_price=Decimal(str(r.get("amount_total", 0))),
                    price_source="odoo",
                    line_total=Decimal(str(r.get("amount_total", 0))),
                )
            ],
            shipments=[],
            created_at=now,
            updated_at=now,
        )


def register_odoo_erp() -> None:
    """Register OdooERPConnector in the global ERP registry."""
    if not erp_registry.has("odoo"):
        erp_registry.register(
            "odoo",
            lambda **kwargs: OdooERPConnector(
                base_url=kwargs.get("base_url", "http://localhost:8069"),
                db=kwargs.get("db", "odoo"),
                uid=int(kwargs.get("uid", 2)),
                api_key=kwargs.get("api_key", ""),
                rpc_caller=kwargs.get("rpc_caller"),
            ),
            info=ODOO_ERP_INFO,
        )

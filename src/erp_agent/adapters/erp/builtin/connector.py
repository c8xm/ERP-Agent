"""BuiltInERPConnector implementing BaseERPConnector over PostgreSQL/SQLAlchemy."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.adapters.erp.builtin.customer_service import CustomerService
from erp_agent.adapters.erp.builtin.inventory_engine import InventoryEngine
from erp_agent.adapters.erp.builtin.order_service import OrderService
from erp_agent.adapters.erp.builtin.sku_service import SKUService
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

BUILTIN_ERP_INFO = ERPProviderInfo(
    provider_key="builtin",
    display_name="Built-In Industrial ERP (PostgreSQL)",
    supports_write=True,
    supports_split_shipments=True,
    supports_reconciliation=True,
)


class BuiltInERPConnector(BaseERPConnector):
    provider_info = BUILTIN_ERP_INFO

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._skus = SKUService(session)
        self._customers = CustomerService(session)
        self._inventory = InventoryEngine(session)
        self._orders = OrderService(session, self._customers, self._inventory)

    # --- Warehouse ---
    async def create_warehouse(self, tenant_id: str, req: WarehouseCreateRequest) -> WarehouseView:
        return await self._skus.create_warehouse(tenant_id, req)

    async def list_warehouses(self, tenant_id: str) -> list[WarehouseView]:
        return await self._skus.list_warehouses(tenant_id)

    # --- SKU ---
    async def create_sku(self, tenant_id: str, req: SKUCreateRequest) -> InternalSKUView:
        return await self._skus.create_sku(tenant_id, req)

    async def get_public_sku(self, tenant_id: str, sku_id: str) -> PublicSKUView:
        return await self._skus.get_public_sku(tenant_id, sku_id)

    async def list_public_skus(
        self, tenant_id: str, *, search: str | None = None, active_only: bool = True
    ) -> list[PublicSKUView]:
        return await self._skus.list_public_skus(tenant_id, search=search, active_only=active_only)

    async def get_internal_sku(self, tenant_id: str, sku_id: str) -> InternalSKUView:
        return await self._skus.get_internal_sku(tenant_id, sku_id)

    # --- Customer & Pricing ---
    async def create_customer(
        self, tenant_id: str, req: CustomerCreateRequest
    ) -> CustomerProfileView:
        return await self._customers.create_customer(tenant_id, req)

    async def get_customer(self, tenant_id: str, customer_id: str) -> CustomerProfileView:
        return await self._customers.get_customer(tenant_id, customer_id)

    async def bind_customer_identity(
        self, tenant_id: str, customer_id: str, req: CustomerIdentityBindRequest
    ) -> CustomerIdentityView:
        return await self._customers.bind_customer_identity(tenant_id, customer_id, req)

    async def resolve_customer_by_identity(
        self, tenant_id: str, *, platform: str, external_user_id: str
    ) -> CustomerProfileView:
        return await self._customers.resolve_customer_by_identity(
            tenant_id, platform=platform, external_user_id=external_user_id
        )

    async def create_price_agreement(
        self, tenant_id: str, customer_id: str, req: PriceAgreementCreateRequest
    ) -> PriceAgreementView:
        return await self._customers.create_price_agreement(tenant_id, customer_id, req)

    async def resolve_customer_price(
        self,
        tenant_id: str,
        *,
        customer_id: str,
        sku_id: str,
        quantity: int = 1,
        at_time: datetime | None = None,
    ) -> ResolvedPriceView:
        return await self._customers.resolve_customer_price(
            tenant_id,
            customer_id=customer_id,
            sku_id=sku_id,
            quantity=quantity,
            at_time=at_time,
        )

    # --- Inventory ---
    async def inbound_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView:
        return await self._inventory.inbound(tenant_id, req)

    async def reserve_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView:
        return await self._inventory.reserve(tenant_id, req)

    async def release_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView:
        return await self._inventory.release(tenant_id, req)

    async def commit_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView:
        return await self._inventory.commit(tenant_id, req)

    async def adjust_outbound_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView:
        return await self._inventory.outbound_adjust(tenant_id, req)

    async def get_stock_snapshot(
        self, tenant_id: str, *, warehouse_id: str, sku_id: str
    ) -> StockSnapshotView:
        return await self._inventory.get_snapshot(
            tenant_id, warehouse_id=warehouse_id, sku_id=sku_id
        )

    async def list_inventory_ledger(
        self,
        tenant_id: str,
        *,
        warehouse_id: str | None = None,
        sku_id: str | None = None,
        limit: int = 100,
    ) -> list[InventoryLedgerEntryView]:
        return await self._inventory.list_ledger(
            tenant_id, warehouse_id=warehouse_id, sku_id=sku_id, limit=limit
        )

    async def reconcile_inventory(self, tenant_id: str) -> ReconciliationReport:
        return await self._inventory.reconcile(tenant_id)

    # --- Orders & Split Shipments ---
    async def create_order(self, tenant_id: str, req: OrderCreateRequest) -> OrderDetailView:
        return await self._orders.create_order(tenant_id, req)

    async def get_order(self, tenant_id: str, order_id: str) -> OrderDetailView:
        return await self._orders.get_order(tenant_id, order_id)

    async def list_orders(
        self,
        tenant_id: str,
        *,
        customer_id: str | None = None,
        status: OrderStatus | None = None,
        limit: int = 50,
    ) -> list[OrderDetailView]:
        return await self._orders.list_orders(
            tenant_id, customer_id=customer_id, status=status, limit=limit
        )

    async def transition_order_status(
        self,
        tenant_id: str,
        order_id: str,
        target_status: OrderStatus,
        *,
        reason: str | None = None,
    ) -> OrderDetailView:
        return await self._orders.transition_order_status(
            tenant_id, order_id, target_status, reason=reason
        )

    async def create_shipment(
        self, tenant_id: str, order_id: str, req: ShipmentCreateRequest
    ) -> ShipmentDetailView:
        return await self._orders.create_shipment(tenant_id, order_id, req)


def register_builtin_erp() -> None:
    """Register BuiltInERPConnector into the global ERP connector registry."""
    if not erp_registry.has("builtin"):
        erp_registry.register(
            "builtin",
            lambda session: BuiltInERPConnector(session=session),
            info=BUILTIN_ERP_INFO,
        )

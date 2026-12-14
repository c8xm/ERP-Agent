"""Outbound ERP port (BaseERPConnector) and strictly typed domain DTOs.

Key security invariant:
    PublicSKUView structurally excludes `cost_price` (with extra="forbid"),
    guaranteeing external customer-facing APIs and CSAgent tools can never
    accidentally serialize or leak internal procurement cost.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class InventoryEventType(StrEnum):
    INBOUND = "inbound"
    OUTBOUND_ADJUST = "outbound_adjust"
    RESERVE = "reserve"
    RELEASE = "release"
    COMMIT = "commit"


class OrderStatus(StrEnum):
    DRAFT = "draft"
    PENDING_PAYMENT = "pending_payment"
    PAID = "paid"
    PARTIALLY_SHIPPED = "partially_shipped"
    SHIPPED = "shipped"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


ALLOWED_ORDER_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.DRAFT: frozenset(
        {OrderStatus.PENDING_PAYMENT, OrderStatus.PAID, OrderStatus.CANCELLED}
    ),
    OrderStatus.PENDING_PAYMENT: frozenset({OrderStatus.PAID, OrderStatus.CANCELLED}),
    OrderStatus.PAID: frozenset(
        {
            OrderStatus.PARTIALLY_SHIPPED,
            OrderStatus.SHIPPED,
            OrderStatus.CANCELLED,
            OrderStatus.REFUNDED,
        }
    ),
    OrderStatus.PARTIALLY_SHIPPED: frozenset({OrderStatus.PARTIALLY_SHIPPED, OrderStatus.SHIPPED}),
    OrderStatus.SHIPPED: frozenset({OrderStatus.COMPLETED, OrderStatus.REFUNDED}),
    OrderStatus.COMPLETED: frozenset({OrderStatus.REFUNDED}),
    OrderStatus.CANCELLED: frozenset(),
    OrderStatus.REFUNDED: frozenset(),
}


class ERPProviderInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_key: str
    display_name: str
    supports_write: bool = True
    supports_split_shipments: bool = True
    supports_reconciliation: bool = True


# === Warehouse DTOs ===


class WarehouseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    location: str | None = Field(default=None, max_length=255)
    is_default: bool = False


class WarehouseView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    code: str
    name: str
    location: str | None = None
    is_default: bool
    is_active: bool
    created_at: datetime


# === SKU DTOs (Structural Cost-Price Isolation) ===


class SKUCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku_code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    category: str | None = Field(default=None, max_length=128)
    spec: str | None = Field(default=None, max_length=255)
    unit: str = Field(default="pcs", min_length=1, max_length=32)
    list_price: Decimal = Field(ge=Decimal("0"))
    cost_price: Decimal = Field(ge=Decimal("0"))
    currency: str = Field(default="CNY", min_length=3, max_length=8)
    attributes: dict[str, Any] = Field(default_factory=dict)


class SKUUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    category: str | None = Field(default=None, max_length=128)
    spec: str | None = Field(default=None, max_length=255)
    unit: str | None = Field(default=None, min_length=1, max_length=32)
    list_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    cost_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    attributes: dict[str, Any] | None = None
    is_active: bool | None = None


class PublicSKUView(BaseModel):
    """External / customer-facing SKU view. Structurally omits `cost_price`."""

    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    sku_code: str
    name: str
    category: str | None = None
    spec: str | None = None
    unit: str
    list_price: Decimal
    currency: str
    attributes: dict[str, Any] = Field(default_factory=dict)
    is_active: bool
    created_at: datetime
    updated_at: datetime


class InternalSKUView(PublicSKUView):
    """Internal operations SKU view including sensitive procurement cost."""

    cost_price: Decimal


# === Customer Identity Graph & Agreement Pricing DTOs ===


class CustomerCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    company_name: str | None = Field(default=None, max_length=255)
    tier: str = Field(default="standard", min_length=1, max_length=32)
    tier_discount_rate: Decimal = Field(default=Decimal("1.0000"), gt=Decimal("0"), le=Decimal("1"))
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=128)
    tags: list[str] = Field(default_factory=list)
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class CustomerIdentityBindRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: str = Field(min_length=1, max_length=32)
    external_user_id: str = Field(min_length=1, max_length=128)
    external_union_id: str | None = Field(default=None, max_length=128)
    channel_account_id: str | None = Field(default=None, max_length=128)
    display_name: str | None = Field(default=None, max_length=128)
    is_verified: bool = True
    raw_profile: dict[str, Any] = Field(default_factory=dict)


class CustomerIdentityView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    customer_id: str
    platform: str
    external_user_id: str
    external_union_id: str | None = None
    channel_account_id: str | None = None
    display_name: str | None = None
    is_verified: bool
    created_at: datetime


class CustomerProfileView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    customer_code: str
    name: str
    company_name: str | None = None
    tier: str
    tier_discount_rate: Decimal
    phone: str | None = None
    email: str | None = None
    tags: list[str] = Field(default_factory=list)
    identities: list[CustomerIdentityView] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class PriceAgreementCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku_id: str = Field(min_length=1, max_length=36)
    agreed_price: Decimal = Field(ge=Decimal("0"))
    currency: str = Field(default="CNY", min_length=3, max_length=8)
    min_qty: int = Field(default=1, ge=1)
    priority: int = Field(default=100, ge=0)
    effective_from: datetime | None = None
    effective_to: datetime | None = None
    notes: str | None = Field(default=None, max_length=500)


class PriceAgreementView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    customer_id: str
    sku_id: str
    agreed_price: Decimal
    currency: str
    min_qty: int
    priority: int
    effective_from: datetime | None = None
    effective_to: datetime | None = None
    is_active: bool
    notes: str | None = None
    created_at: datetime


class ResolvedPriceView(BaseModel):
    """Customer-specific quote output; never includes SKU cost_price."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    customer_id: str
    sku_id: str
    sku_code: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    currency: str
    price_source: str  # "agreement" | "tier" | "list"
    agreement_id: str | None = None
    list_price: Decimal


# === Inventory Engine DTOs ===


class InventoryMovementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    warehouse_id: str = Field(min_length=1, max_length=36)
    sku_id: str = Field(min_length=1, max_length=36)
    quantity: int = Field(gt=0)
    idempotency_key: str = Field(min_length=1, max_length=128)
    reference_type: str | None = Field(default=None, max_length=64)
    reference_id: str | None = Field(default=None, max_length=64)
    operator: str = Field(default="system", min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=500)


class StockSnapshotView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    warehouse_id: str
    sku_id: str
    on_hand_qty: int
    reserved_qty: int
    available_qty: int
    version: int
    updated_at: datetime


class InventoryLedgerEntryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    warehouse_id: str
    sku_id: str
    event_type: InventoryEventType
    qty_delta_on_hand: int
    qty_delta_reserved: int
    balance_on_hand_after: int
    balance_reserved_after: int
    reference_type: str | None = None
    reference_id: str | None = None
    idempotency_key: str
    operator: str
    note: str | None = None
    created_at: datetime


class ReconciliationDiscrepancy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    warehouse_id: str
    sku_id: str
    balance_on_hand: int
    ledger_on_hand: int
    balance_reserved: int
    ledger_reserved: int


class ReconciliationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    checked_pairs: int
    is_consistent: bool
    discrepancies: list[ReconciliationDiscrepancy] = Field(default_factory=list)
    checked_at: datetime


# === Order & Split-Package Shipment DTOs ===


class OrderItemCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku_id: str = Field(min_length=1, max_length=36)
    warehouse_id: str = Field(min_length=1, max_length=36)
    quantity: int = Field(gt=0)
    override_unit_price: Decimal | None = Field(default=None, ge=Decimal("0"))


class OrderCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_no: str | None = Field(default=None, min_length=1, max_length=64)
    customer_id: str = Field(min_length=1, max_length=36)
    channel_platform: str = Field(default="web", min_length=1, max_length=32)
    external_order_ref: str | None = Field(default=None, max_length=128)
    shipping_address: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str = Field(min_length=1, max_length=128)
    items: list[OrderItemCreateRequest] = Field(min_length=1)


class OrderItemView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    sku_id: str
    sku_code: str
    sku_name: str
    warehouse_id: str
    ordered_qty: int
    shipped_qty: int
    remaining_qty: int
    unit_price: Decimal
    price_source: str
    line_total: Decimal


class ShipmentItemCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_item_id: str = Field(min_length=1, max_length=36)
    quantity: int = Field(gt=0)
    serial_numbers: list[str] = Field(default_factory=list)

    @field_validator("serial_numbers")
    @classmethod
    def validate_serial_numbers(cls, values: list[str]) -> list[str]:
        cleaned = [v.strip() for v in values if v.strip()]
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("Duplicate serial_numbers in shipment item")
        return cleaned


class ShipmentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shipment_no: str | None = Field(default=None, min_length=1, max_length=64)
    carrier: str = Field(min_length=1, max_length=64)
    tracking_number: str = Field(min_length=1, max_length=128)
    package_no: int = Field(default=1, ge=1)
    weight_kg: Decimal | None = Field(default=None, ge=Decimal("0"))
    packing_photo_urls: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=1000)
    operator: str = Field(default="warehouse", min_length=1, max_length=64)
    items: list[ShipmentItemCreateRequest] = Field(min_length=1)


class ShipmentItemView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    order_item_id: str
    sku_id: str
    warehouse_id: str
    quantity: int
    serial_numbers: list[str] = Field(default_factory=list)


class ShipmentDetailView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    order_id: str
    shipment_no: str
    carrier: str
    tracking_number: str
    package_no: int
    weight_kg: Decimal | None = None
    packing_photo_urls: list[str] = Field(default_factory=list)
    notes: str | None = None
    shipped_at: datetime
    items: list[ShipmentItemView] = Field(default_factory=list)


class OrderDetailView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    order_no: str
    customer_id: str
    status: OrderStatus
    channel_platform: str
    external_order_ref: str | None = None
    currency: str
    total_amount: Decimal
    shipping_address: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None
    items: list[OrderItemView] = Field(default_factory=list)
    shipments: list[ShipmentDetailView] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class BaseERPConnector(ABC):
    """Standard hexagonal port for all ERP backends.

    BuiltInERP implements this natively; future external ERP connectors
    (Jushuitan, Wangdiantong, Kingdee, Yonyou, Odoo) implement the same
    contract and register in `erp_registry` with zero core refactoring.
    """

    provider_info: ERPProviderInfo

    # --- Warehouse ---
    @abstractmethod
    async def create_warehouse(
        self, tenant_id: str, req: WarehouseCreateRequest
    ) -> WarehouseView: ...

    @abstractmethod
    async def list_warehouses(self, tenant_id: str) -> list[WarehouseView]: ...

    # --- SKU (Strict Public vs Internal Separation) ---
    @abstractmethod
    async def create_sku(self, tenant_id: str, req: SKUCreateRequest) -> InternalSKUView: ...

    @abstractmethod
    async def get_public_sku(self, tenant_id: str, sku_id: str) -> PublicSKUView: ...

    @abstractmethod
    async def list_public_skus(
        self, tenant_id: str, *, search: str | None = None, active_only: bool = True
    ) -> list[PublicSKUView]: ...

    @abstractmethod
    async def get_internal_sku(self, tenant_id: str, sku_id: str) -> InternalSKUView: ...

    # --- Customer Identity Graph & Pricing ---
    @abstractmethod
    async def create_customer(
        self, tenant_id: str, req: CustomerCreateRequest
    ) -> CustomerProfileView: ...

    @abstractmethod
    async def get_customer(self, tenant_id: str, customer_id: str) -> CustomerProfileView: ...

    @abstractmethod
    async def bind_customer_identity(
        self, tenant_id: str, customer_id: str, req: CustomerIdentityBindRequest
    ) -> CustomerIdentityView: ...

    @abstractmethod
    async def resolve_customer_by_identity(
        self, tenant_id: str, *, platform: str, external_user_id: str
    ) -> CustomerProfileView: ...

    @abstractmethod
    async def create_price_agreement(
        self, tenant_id: str, customer_id: str, req: PriceAgreementCreateRequest
    ) -> PriceAgreementView: ...

    @abstractmethod
    async def resolve_customer_price(
        self,
        tenant_id: str,
        *,
        customer_id: str,
        sku_id: str,
        quantity: int = 1,
        at_time: datetime | None = None,
    ) -> ResolvedPriceView: ...

    # --- Immutable Double-Entry Inventory ---
    @abstractmethod
    async def inbound_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView: ...

    @abstractmethod
    async def reserve_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView: ...

    @abstractmethod
    async def release_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView: ...

    @abstractmethod
    async def commit_stock(
        self, tenant_id: str, req: InventoryMovementRequest
    ) -> StockSnapshotView: ...

    @abstractmethod
    async def get_stock_snapshot(
        self, tenant_id: str, *, warehouse_id: str, sku_id: str
    ) -> StockSnapshotView: ...

    @abstractmethod
    async def list_inventory_ledger(
        self,
        tenant_id: str,
        *,
        warehouse_id: str | None = None,
        sku_id: str | None = None,
        limit: int = 100,
    ) -> list[InventoryLedgerEntryView]: ...

    @abstractmethod
    async def reconcile_inventory(self, tenant_id: str) -> ReconciliationReport: ...

    # --- Order FSM & Split-Package Shipments ---
    @abstractmethod
    async def create_order(self, tenant_id: str, req: OrderCreateRequest) -> OrderDetailView: ...

    @abstractmethod
    async def get_order(self, tenant_id: str, order_id: str) -> OrderDetailView: ...

    @abstractmethod
    async def list_orders(
        self,
        tenant_id: str,
        *,
        customer_id: str | None = None,
        status: OrderStatus | None = None,
        limit: int = 50,
    ) -> list[OrderDetailView]: ...

    @abstractmethod
    async def transition_order_status(
        self,
        tenant_id: str,
        order_id: str,
        target_status: OrderStatus,
        *,
        reason: str | None = None,
    ) -> OrderDetailView: ...

    @abstractmethod
    async def create_shipment(
        self, tenant_id: str, order_id: str, req: ShipmentCreateRequest
    ) -> ShipmentDetailView: ...

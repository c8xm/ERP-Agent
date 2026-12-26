"""Native multi-tenant ORM schema for ERP-Agent Phase 1 (BuiltInERP)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from erp_agent.core.exceptions import ImmutableLedgerError
from erp_agent.db.base import Base, JSONVariant, TenantMixin, TimestampMixin, new_uuid, utcnow


class Tenant(Base, TimestampMixin):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    erp_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="builtin")
    erp_config: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Warehouse(Base, TenantMixin, TimestampMixin):
    __tablename__ = "warehouses"
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_warehouses_tenant_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ProductSKU(Base, TenantMixin, TimestampMixin):
    """Master SKU table.

    Note: `cost_price` is strictly shielded from public/CSAgent queries via
    explicit column projections, `PublicSKUView`, and PostgreSQL `v_public_skus`.
    """

    __tablename__ = "product_skus"
    __table_args__ = (
        UniqueConstraint("tenant_id", "sku_code", name="uq_product_skus_tenant_code"),
        CheckConstraint("list_price >= 0", name="ck_product_skus_list_price_non_neg"),
        CheckConstraint("cost_price >= 0", name="ck_product_skus_cost_price_non_neg"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    sku_code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    spec: Mapped[str | None] = mapped_column(String(255), nullable=True)
    unit: Mapped[str] = mapped_column(String(32), nullable=False, default="pcs")
    list_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    cost_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Customer(Base, TenantMixin, TimestampMixin):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "customer_code", name="uq_customers_tenant_code"),
        CheckConstraint(
            "tier_discount_rate > 0 AND tier_discount_rate <= 1",
            name="ck_customers_tier_discount_rate",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    customer_code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tier: Mapped[str] = mapped_column(String(32), nullable=False, default="standard")
    tier_discount_rate: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, default=Decimal("1.0000")
    )
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tags: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)

    identities: Mapped[list[CustomerIdentity]] = relationship(
        back_populates="customer",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class CustomerIdentity(Base, TenantMixin, TimestampMixin):
    """Cross-platform identity graph linking QQ/WeCom/WeChat/Feishu/DingTalk/etc. to Customer."""

    __tablename__ = "customer_identities"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "platform",
            "external_user_id",
            name="uq_customer_identities_tenant_platform_ext",
        ),
        Index("ix_customer_identities_tenant_customer", "tenant_id", "customer_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    external_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_union_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    channel_account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    raw_profile: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)

    customer: Mapped[Customer] = relationship(back_populates="identities")


class CustomerPriceAgreement(Base, TenantMixin, TimestampMixin):
    """Customer-specific negotiated SKU contract pricing."""

    __tablename__ = "customer_price_agreements"
    __table_args__ = (
        CheckConstraint("agreed_price >= 0", name="ck_price_agreements_non_neg"),
        CheckConstraint("min_qty >= 1", name="ck_price_agreements_min_qty"),
        Index(
            "ix_price_agreements_lookup",
            "tenant_id",
            "customer_id",
            "sku_id",
            "is_active",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    sku_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("product_skus.id", ondelete="CASCADE"), nullable=False
    )
    agreed_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    min_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)


class InventoryBalance(Base, TenantMixin, TimestampMixin):
    """Mutable stock summary table guarded by row locks, optimistic version, and CHECKs."""

    __tablename__ = "inventory_balances"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "warehouse_id",
            "sku_id",
            name="uq_inventory_balances_tenant_wh_sku",
        ),
        CheckConstraint("on_hand_qty >= 0", name="ck_inv_balance_on_hand_non_neg"),
        CheckConstraint("reserved_qty >= 0", name="ck_inv_balance_reserved_non_neg"),
        CheckConstraint(
            "on_hand_qty >= reserved_qty",
            name="ck_inv_balance_available_non_neg",
        ),
        CheckConstraint("version >= 1", name="ck_inv_balance_version_positive"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    warehouse_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    sku_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("product_skus.id", ondelete="RESTRICT"), nullable=False
    )
    on_hand_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reserved_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    @property
    def available_qty(self) -> int:
        return self.on_hand_qty - self.reserved_qty


class InventoryLedger(Base, TenantMixin):
    """Append-only immutable stock movement ledger (double-entry with InventoryBalance)."""

    __tablename__ = "inventory_ledger"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_inventory_ledger_tenant_idempotency",
        ),
        Index(
            "ix_inventory_ledger_tenant_wh_sku_time",
            "tenant_id",
            "warehouse_id",
            "sku_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    warehouse_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    sku_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("product_skus.id", ondelete="RESTRICT"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    qty_delta_on_hand: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    qty_delta_reserved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    balance_on_hand_after: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_reserved_after: Mapped[int] = mapped_column(Integer, nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reference_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    operator: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


@event.listens_for(InventoryLedger, "before_update")
def _prevent_ledger_update(_mapper: Any, _connection: Any, _target: Any) -> None:
    raise ImmutableLedgerError("inventory_ledger is append-only; UPDATE is strictly prohibited.")


@event.listens_for(InventoryLedger, "before_delete")
def _prevent_ledger_delete(_mapper: Any, _connection: Any, _target: Any) -> None:
    raise ImmutableLedgerError("inventory_ledger is append-only; DELETE is strictly prohibited.")


class Order(Base, TenantMixin, TimestampMixin):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "order_no", name="uq_orders_tenant_order_no"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_orders_tenant_idempotency"),
        Index("ix_orders_tenant_customer_status", "tenant_id", "customer_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    order_no: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_payment")
    channel_platform: Mapped[str] = mapped_column(String(32), nullable=False, default="web")
    external_order_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 4), nullable=False, default=Decimal("0")
    )
    shipping_address: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)

    items: Mapped[list[OrderItem]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    shipments: Mapped[list[OrderShipment]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class OrderItem(Base, TenantMixin, TimestampMixin):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("ordered_qty > 0", name="ck_order_items_ordered_positive"),
        CheckConstraint("shipped_qty >= 0", name="ck_order_items_shipped_non_neg"),
        CheckConstraint("shipped_qty <= ordered_qty", name="ck_order_items_no_overship"),
        Index("ix_order_items_tenant_order", "tenant_id", "order_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    order_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    sku_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("product_skus.id", ondelete="RESTRICT"), nullable=False
    )
    sku_code: Mapped[str] = mapped_column(String(64), nullable=False)
    sku_name: Mapped[str] = mapped_column(String(255), nullable=False)
    warehouse_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    ordered_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    shipped_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    price_source: Mapped[str] = mapped_column(String(32), nullable=False, default="list")
    line_total: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)

    order: Mapped[Order] = relationship(back_populates="items")


class OrderShipment(Base, TenantMixin, TimestampMixin):
    """Split-package shipment with carrier, tracking number, and packing photos."""

    __tablename__ = "order_shipments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "shipment_no", name="uq_order_shipments_tenant_no"),
        Index("ix_order_shipments_tenant_order", "tenant_id", "order_id"),
        Index("ix_order_shipments_tenant_tracking", "tenant_id", "tracking_number"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    order_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    shipment_no: Mapped[str] = mapped_column(String(64), nullable=False)
    carrier: Mapped[str] = mapped_column(String(64), nullable=False)
    tracking_number: Mapped[str] = mapped_column(String(128), nullable=False)
    package_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    packing_photo_urls: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    operator: Mapped[str] = mapped_column(String(64), nullable=False, default="warehouse")
    shipped_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    order: Mapped[Order] = relationship(back_populates="shipments")
    items: Mapped[list[OrderShipmentItem]] = relationship(
        back_populates="shipment",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class OrderShipmentItem(Base, TenantMixin):
    """Line-level split shipment detail including unit serial numbers (SNs)."""

    __tablename__ = "order_shipment_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_shipment_items_qty_positive"),
        Index("ix_shipment_items_tenant_shipment", "tenant_id", "shipment_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    shipment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("order_shipments.id", ondelete="CASCADE"), nullable=False
    )
    order_item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("order_items.id", ondelete="RESTRICT"), nullable=False
    )
    sku_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("product_skus.id", ondelete="RESTRICT"), nullable=False
    )
    warehouse_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    serial_numbers: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    shipment: Mapped[OrderShipment] = relationship(back_populates="items")


# === Phase 2: Omnichannel Conversations, Static RAG Knowledge, and Ops Approvals ===


class ConversationTurn(Base, TenantMixin, TimestampMixin):
    """Omnichannel conversation log feeding offline PII-redacted self-learning."""

    __tablename__ = "conversation_turns"
    __table_args__ = (
        Index(
            "ix_conv_turns_tenant_conv_time",
            "tenant_id",
            "platform",
            "conversation_id",
            "created_at",
        ),
        Index("ix_conv_turns_tenant_unlearned", "tenant_id", "learned_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    conversation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    customer_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    user_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ai_draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    final_reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    human_edited_reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_human_takeover: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    suppressed_by_silence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    learned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KnowledgeDocument(Base, TenantMixin, TimestampMixin):
    """PII-redacted static FAQ / policy knowledge base (separated from dynamic ERP data)."""

    __tablename__ = "knowledge_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "content_hash", name="uq_knowledge_docs_tenant_hash"),
        Index("ix_knowledge_docs_tenant_category", "tenant_id", "category", "is_active"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="faq")
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    source_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_json: Mapped[list[float]] = mapped_column(JSONVariant, nullable=False, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class OpsApprovalRequest(Base, TenantMixin, TimestampMixin):
    """Human-in-the-loop approval record paired with LangGraph OpsAgent interrupt()."""

    __tablename__ = "ops_approval_requests"
    __table_args__ = (
        UniqueConstraint("tenant_id", "thread_id", name="uq_ops_approvals_tenant_thread"),
        Index("ix_ops_approvals_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    requested_by: Mapped[str] = mapped_column(String(64), nullable=False, default="ops_agent")
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)


class RawMessage(Base, TenantMixin, TimestampMixin):
    __tablename__ = "raw_messages"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    conversation_key: Mapped[str] = mapped_column(String(64), index=True)
    sender_key: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(24))
    body: Mapped[str] = mapped_column(Text)
    quote_key: Mapped[str | None] = mapped_column(String(64))
    mentions: Mapped[list] = mapped_column(JSONVariant, default=list)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    processed: Mapped[bool] = mapped_column(default=False)


class TrialMessageRef(Base):
    """Trial-only lookup for recycled OneBot IDs. Retain no QQ identifiers."""

    __tablename__ = "trial_message_refs"
    id: Mapped[str] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="CASCADE"), primary_key=True
    )
    original: Mapped[str] = mapped_column(String(64), index=True)


class DemandCheck(Base, TenantMixin, TimestampMixin):
    """One progress marker per source. Only the final fragment owns a demand."""

    __tablename__ = "demand_checks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    category: Mapped[str] = mapped_column(String(24), default="")
    product: Mapped[str] = mapped_column(String(50), default="")
    origin: Mapped[str] = mapped_column(String(12))
    fragments: Mapped[list] = mapped_column(JSONVariant, default=list)
    topic: Mapped[str] = mapped_column(String(64), default="", index=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GapProgress(Base, TenantMixin):
    """Anonymized thread binding and durable, per-question review cursor."""

    __tablename__ = "gap_progress"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    conversation_key: Mapped[str] = mapped_column(String(64), index=True)
    sender_key: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(24))
    cursor_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cursor_id: Mapped[str] = mapped_column(String(64), default="")
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GapEdit(Base, TenantMixin, TimestampMixin):
    """Operator-owned fields. The learning worker never writes this table."""

    __tablename__ = "gap_edits"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    question: Mapped[str] = mapped_column(String(255))
    model_name: Mapped[str] = mapped_column(String(50))
    answer: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(default=1)


class GapContext(Base, TenantMixin, TimestampMixin):
    """Local only. Never retrieved as approved knowledge or a QQ reply."""

    __tablename__ = "gap_contexts"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_name: Mapped[str] = mapped_column(String(50))
    answer: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(String(255))
    evidence: Mapped[list] = mapped_column(JSONVariant)


class ProductCheck(Base, TenantMixin, TimestampMixin):
    """Trial product review progress. Only keep sanitized questions past raw expiry."""

    __tablename__ = "product_checks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    question: Mapped[str] = mapped_column(String(255), default="")
    product: Mapped[str] = mapped_column(String(50), default="")
    origin: Mapped[str] = mapped_column(String(12))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ThreadCheck(Base, TenantMixin, TimestampMixin):
    """Progress only. A completed window must not be billed again on restart."""

    __tablename__ = "thread_checks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)


class GroupInsight(Base, TenantMixin, TimestampMixin):
    """One local decision per source event, independent of raw message expiry."""

    __tablename__ = "group_insights"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    conversation_key: Mapped[str] = mapped_column(String(64), index=True)
    sender_key: Mapped[str] = mapped_column(String(64))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    kind: Mapped[str] = mapped_column(String(12), index=True)
    product: Mapped[str] = mapped_column(String(48))
    category: Mapped[str] = mapped_column(String(32))
    summary: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(32))
    question_id: Mapped[str | None] = mapped_column(String(64), index=True)
    candidate_id: Mapped[str | None] = mapped_column(String(64), index=True)


class ReplyDraft(Base, TenantMixin, TimestampMixin):
    """One durable delivery record per turn. Unknown outcomes are never retried."""

    __tablename__ = "reply_drafts"
    id: Mapped[str] = mapped_column(ForeignKey("conversation_turns.id"), primary_key=True)
    adapter: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), index=True)
    receipt: Mapped[str | None] = mapped_column(String(128))
    score: Mapped[float]
    evidence: Mapped[list] = mapped_column(JSONVariant, default=list)


class Silence(Base, TenantMixin):
    __tablename__ = "channel_silences"
    id: Mapped[str] = mapped_column(String(256), primary_key=True)
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DailyBudget(Base, TenantMixin):
    __tablename__ = "llm_daily_budgets"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    tokens: Mapped[int]


class Usage(Base, TenantMixin, TimestampMixin):
    __tablename__ = "llm_usage_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    model: Mapped[str]
    purpose: Mapped[str]
    client_key: Mapped[str] = mapped_column(index=True)
    status: Mapped[str]
    tokens: Mapped[int]
    cost: Mapped[float | None]
    duration_ms: Mapped[int | None]


class KnowledgeEmbedding(Base, TenantMixin):
    __tablename__ = "knowledge_embeddings"
    document_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), primary_key=True
    )
    model_key: Mapped[str] = mapped_column(String(256), primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    vector: Mapped[list] = mapped_column(JSONVariant)


class FaultTrace(Base, TenantMixin):
    """Scoped fault facts, never raw chat or QQ numbers."""

    __tablename__ = "fault_traces"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    thread: Mapped[str] = mapped_column(String(64), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    details: Mapped[dict] = mapped_column(JSONVariant)


class Candidate(Base, TenantMixin, TimestampMixin):
    __tablename__ = "qa_candidates"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    sources: Mapped[list] = mapped_column(JSONVariant, default=list)
    confidence: Mapped[float]
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    note: Mapped[str] = mapped_column(Text, default="")


class KnowledgeVersion(Base, TenantMixin, TimestampMixin):
    __tablename__ = "knowledge_versions"
    __table_args__ = (UniqueConstraint("tenant_id", "item", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    item: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int]
    document_id: Mapped[str] = mapped_column(ForeignKey("knowledge_documents.id"))
    candidate_id: Mapped[str] = mapped_column(ForeignKey("qa_candidates.id"))
    reviewer: Mapped[str]
    note: Mapped[str]


class Feedback(Base, TenantMixin, TimestampMixin):
    __tablename__ = "feedback_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    turn_id: Mapped[str | None] = mapped_column(ForeignKey("conversation_turns.id"))
    method: Mapped[str]
    correction: Mapped[str] = mapped_column(Text)
    original: Mapped[str] = mapped_column(Text)

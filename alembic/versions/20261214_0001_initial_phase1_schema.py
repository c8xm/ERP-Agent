"""Initial Phase 1 native multi-tenant BuiltInERP schema.

Includes:
- Multi-tenant warehouses, SKUs, customers, cross-platform customer_identities,
  customer_price_agreements
- Immutable double-entry inventory_balances + inventory_ledger (with PG trigger)
- Orders, order_items, split-package order_shipments + order_shipment_items
- PostgreSQL structural public SKU view `v_public_skus` omitting `cost_price`

Revision ID: 20261214_0001
Revises:
Create Date: 2026-12-14 16:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261214_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    json_t = _json_type()

    op.create_table(
        "tenants",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("erp_provider", sa.String(64), nullable=False, server_default="builtin"),
        sa.Column("erp_config", json_t, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "warehouses",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("location", sa.String(255), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_warehouses_tenant_code"),
    )
    op.create_index("ix_warehouses_tenant_id", "warehouses", ["tenant_id"])

    op.create_table(
        "product_skus",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("sku_code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("category", sa.String(128), nullable=True),
        sa.Column("spec", sa.String(255), nullable=True),
        sa.Column("unit", sa.String(32), nullable=False, server_default="pcs"),
        sa.Column("list_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("cost_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False, server_default="CNY"),
        sa.Column("attributes", json_t, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "sku_code", name="uq_product_skus_tenant_code"),
        sa.CheckConstraint("list_price >= 0", name="ck_product_skus_list_price_non_neg"),
        sa.CheckConstraint("cost_price >= 0", name="ck_product_skus_cost_price_non_neg"),
    )
    op.create_index("ix_product_skus_tenant_id", "product_skus", ["tenant_id"])
    op.create_index("ix_product_skus_category", "product_skus", ["category"])

    op.create_table(
        "customers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("customer_code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("company_name", sa.String(255), nullable=True),
        sa.Column("tier", sa.String(32), nullable=False, server_default="standard"),
        sa.Column("tier_discount_rate", sa.Numeric(6, 4), nullable=False, server_default="1.0000"),
        sa.Column("phone", sa.String(32), nullable=True),
        sa.Column("email", sa.String(128), nullable=True),
        sa.Column("tags", json_t, nullable=False),
        sa.Column("metadata_json", json_t, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "customer_code", name="uq_customers_tenant_code"),
        sa.CheckConstraint(
            "tier_discount_rate > 0 AND tier_discount_rate <= 1",
            name="ck_customers_tier_discount_rate",
        ),
    )
    op.create_index("ix_customers_tenant_id", "customers", ["tenant_id"])

    op.create_table(
        "customer_identities",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column(
            "customer_id",
            sa.String(36),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("external_user_id", sa.String(128), nullable=False),
        sa.Column("external_union_id", sa.String(128), nullable=True),
        sa.Column("channel_account_id", sa.String(128), nullable=True),
        sa.Column("display_name", sa.String(128), nullable=True),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("raw_profile", json_t, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id",
            "platform",
            "external_user_id",
            name="uq_customer_identities_tenant_platform_ext",
        ),
    )
    op.create_index("ix_customer_identities_tenant_id", "customer_identities", ["tenant_id"])
    op.create_index(
        "ix_customer_identities_tenant_customer",
        "customer_identities",
        ["tenant_id", "customer_id"],
    )
    op.create_index(
        "ix_customer_identities_external_union_id",
        "customer_identities",
        ["external_union_id"],
    )

    op.create_table(
        "customer_price_agreements",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column(
            "customer_id",
            sa.String(36),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "sku_id",
            sa.String(36),
            sa.ForeignKey("product_skus.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("agreed_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False, server_default="CNY"),
        sa.Column("min_qty", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("notes", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("agreed_price >= 0", name="ck_price_agreements_non_neg"),
        sa.CheckConstraint("min_qty >= 1", name="ck_price_agreements_min_qty"),
    )
    op.create_index(
        "ix_customer_price_agreements_tenant_id",
        "customer_price_agreements",
        ["tenant_id"],
    )
    op.create_index(
        "ix_price_agreements_lookup",
        "customer_price_agreements",
        ["tenant_id", "customer_id", "sku_id", "is_active"],
    )

    op.create_table(
        "inventory_balances",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column(
            "warehouse_id",
            sa.String(36),
            sa.ForeignKey("warehouses.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "sku_id",
            sa.String(36),
            sa.ForeignKey("product_skus.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("on_hand_qty", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reserved_qty", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id",
            "warehouse_id",
            "sku_id",
            name="uq_inventory_balances_tenant_wh_sku",
        ),
        sa.CheckConstraint("on_hand_qty >= 0", name="ck_inv_balance_on_hand_non_neg"),
        sa.CheckConstraint("reserved_qty >= 0", name="ck_inv_balance_reserved_non_neg"),
        sa.CheckConstraint(
            "on_hand_qty >= reserved_qty",
            name="ck_inv_balance_available_non_neg",
        ),
        sa.CheckConstraint("version >= 1", name="ck_inv_balance_version_positive"),
    )
    op.create_index("ix_inventory_balances_tenant_id", "inventory_balances", ["tenant_id"])

    op.create_table(
        "inventory_ledger",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column(
            "warehouse_id",
            sa.String(36),
            sa.ForeignKey("warehouses.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "sku_id",
            sa.String(36),
            sa.ForeignKey("product_skus.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("qty_delta_on_hand", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("qty_delta_reserved", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("balance_on_hand_after", sa.Integer(), nullable=False),
        sa.Column("balance_reserved_after", sa.Integer(), nullable=False),
        sa.Column("reference_type", sa.String(64), nullable=True),
        sa.Column("reference_id", sa.String(64), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("operator", sa.String(64), nullable=False, server_default="system"),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_inventory_ledger_tenant_idempotency",
        ),
    )
    op.create_index("ix_inventory_ledger_tenant_id", "inventory_ledger", ["tenant_id"])
    op.create_index(
        "ix_inventory_ledger_tenant_wh_sku_time",
        "inventory_ledger",
        ["tenant_id", "warehouse_id", "sku_id", "created_at"],
    )

    op.create_table(
        "orders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("order_no", sa.String(64), nullable=False),
        sa.Column(
            "customer_id",
            sa.String(36),
            sa.ForeignKey("customers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending_payment"),
        sa.Column("channel_platform", sa.String(32), nullable=False, server_default="web"),
        sa.Column("external_order_ref", sa.String(128), nullable=True),
        sa.Column("currency", sa.String(8), nullable=False, server_default="CNY"),
        sa.Column("total_amount", sa.Numeric(14, 4), nullable=False, server_default="0"),
        sa.Column("shipping_address", json_t, nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "order_no", name="uq_orders_tenant_order_no"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_orders_tenant_idempotency"),
    )
    op.create_index("ix_orders_tenant_id", "orders", ["tenant_id"])
    op.create_index(
        "ix_orders_tenant_customer_status",
        "orders",
        ["tenant_id", "customer_id", "status"],
    )

    op.create_table(
        "order_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column(
            "order_id",
            sa.String(36),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "sku_id",
            sa.String(36),
            sa.ForeignKey("product_skus.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("sku_code", sa.String(64), nullable=False),
        sa.Column("sku_name", sa.String(255), nullable=False),
        sa.Column(
            "warehouse_id",
            sa.String(36),
            sa.ForeignKey("warehouses.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("ordered_qty", sa.Integer(), nullable=False),
        sa.Column("shipped_qty", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("price_source", sa.String(32), nullable=False, server_default="list"),
        sa.Column("line_total", sa.Numeric(14, 4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ordered_qty > 0", name="ck_order_items_ordered_positive"),
        sa.CheckConstraint("shipped_qty >= 0", name="ck_order_items_shipped_non_neg"),
        sa.CheckConstraint("shipped_qty <= ordered_qty", name="ck_order_items_no_overship"),
    )
    op.create_index("ix_order_items_tenant_id", "order_items", ["tenant_id"])
    op.create_index("ix_order_items_tenant_order", "order_items", ["tenant_id", "order_id"])

    op.create_table(
        "order_shipments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column(
            "order_id",
            sa.String(36),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("shipment_no", sa.String(64), nullable=False),
        sa.Column("carrier", sa.String(64), nullable=False),
        sa.Column("tracking_number", sa.String(128), nullable=False),
        sa.Column("package_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("weight_kg", sa.Numeric(10, 3), nullable=True),
        sa.Column("packing_photo_urls", json_t, nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("operator", sa.String(64), nullable=False, server_default="warehouse"),
        sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "shipment_no", name="uq_order_shipments_tenant_no"),
    )
    op.create_index("ix_order_shipments_tenant_id", "order_shipments", ["tenant_id"])
    op.create_index("ix_order_shipments_tenant_order", "order_shipments", ["tenant_id", "order_id"])
    op.create_index(
        "ix_order_shipments_tenant_tracking",
        "order_shipments",
        ["tenant_id", "tracking_number"],
    )

    op.create_table(
        "order_shipment_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column(
            "shipment_id",
            sa.String(36),
            sa.ForeignKey("order_shipments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "order_item_id",
            sa.String(36),
            sa.ForeignKey("order_items.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "sku_id",
            sa.String(36),
            sa.ForeignKey("product_skus.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id",
            sa.String(36),
            sa.ForeignKey("warehouses.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("serial_numbers", json_t, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_shipment_items_qty_positive"),
    )
    op.create_index("ix_order_shipment_items_tenant_id", "order_shipment_items", ["tenant_id"])
    op.create_index(
        "ix_shipment_items_tenant_shipment",
        "order_shipment_items",
        ["tenant_id", "shipment_id"],
    )

    # Structural DB-level view stripping `cost_price` (works on PostgreSQL & SQLite)
    op.execute(
        """
        CREATE VIEW v_public_skus AS
        SELECT
            id,
            tenant_id,
            sku_code,
            name,
            category,
            spec,
            unit,
            list_price,
            currency,
            attributes,
            is_active,
            created_at,
            updated_at
        FROM product_skus
        """
    )

    # DB-level immutability trigger on inventory_ledger for PostgreSQL
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            """
            CREATE OR REPLACE FUNCTION prevent_inventory_ledger_mutation()
            RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'inventory_ledger is append-only; % is prohibited', TG_OP;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute(
            """
            CREATE TRIGGER trg_inventory_ledger_immutable
            BEFORE UPDATE OR DELETE ON inventory_ledger
            FOR EACH ROW
            EXECUTE FUNCTION prevent_inventory_ledger_mutation();
            """
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_inventory_ledger_immutable ON inventory_ledger")
        op.execute("DROP FUNCTION IF EXISTS prevent_inventory_ledger_mutation()")

    op.execute("DROP VIEW IF EXISTS v_public_skus")

    op.drop_table("order_shipment_items")
    op.drop_table("order_shipments")
    op.drop_table("order_items")
    op.drop_table("orders")
    op.drop_table("inventory_ledger")
    op.drop_table("inventory_balances")
    op.drop_table("customer_price_agreements")
    op.drop_table("customer_identities")
    op.drop_table("customers")
    op.drop_table("product_skus")
    op.drop_table("warehouses")
    op.drop_table("tenants")

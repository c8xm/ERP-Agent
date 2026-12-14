"""Seed sample warehouse, SKU, stock, VIP QQ customer, and static FAQ for Lite Mode testing."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.core.exceptions import ConflictError
from erp_agent.db.base import Base
from erp_agent.db.session import build_async_engine
from erp_agent.learning.rag_store import KnowledgeRAGStore
from erp_agent.ports.erp import (
    CustomerCreateRequest,
    CustomerIdentityBindRequest,
    InventoryMovementRequest,
    PriceAgreementCreateRequest,
    SKUCreateRequest,
    WarehouseCreateRequest,
)


async def seed_demo(db_url: str = "sqlite+aiosqlite:///./data/erp_agent_lite.db") -> None:
    if db_url.startswith("sqlite") and ":///" in db_url:
        Path(db_url.split(":///", 1)[1]).parent.mkdir(parents=True, exist_ok=True)

    engine = build_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    tenant = "default"
    async with factory() as session:
        erp = BuiltInERPConnector(session)
        try:
            wh = await erp.create_warehouse(
                tenant, WarehouseCreateRequest(code="SZ-MAIN", name="深圳现货总仓", is_default=True)
            )
            sku = await erp.create_sku(
                tenant,
                SKUCreateRequest(
                    sku_code="KTP-R2",
                    name="KTPocket R2 掌机（镁合金版）",
                    category="handheld",
                    list_price=Decimal("1599.00"),
                    cost_price=Decimal("720.00"),
                ),
            )
            await erp.inbound_stock(
                tenant,
                InventoryMovementRequest(
                    warehouse_id=wh.id,
                    sku_id=sku.id,
                    quantity=42,
                    idempotency_key="demo-seed-42",
                ),
            )
            cust = await erp.create_customer(
                tenant,
                CustomerCreateRequest(
                    customer_code="VIP-QQ-01",
                    name="测试VIP客户",
                    tier="vip",
                ),
            )
            await erp.bind_customer_identity(
                tenant,
                cust.id,
                CustomerIdentityBindRequest(
                    platform="qq",
                    external_user_id="10001234",
                    display_name="测试VIP QQ",
                ),
            )
            await erp.create_price_agreement(
                tenant,
                cust.id,
                PriceAgreementCreateRequest(
                    sku_id=sku.id,
                    agreed_price=Decimal("1399.00"),
                    min_qty=1,
                ),
            )
            rag = KnowledgeRAGStore(session)
            await rag.upsert_document(
                tenant,
                title="质保与发货政策",
                content="每天 16:00 前付款当天顺丰发出，主机享 1 年官方质保、7 天无理由退换。",
                category="policy",
            )
            print("[OK] Demo data seeded into ./data/erp_agent_lite.db")
        except ConflictError:
            print("[INFO] Demo data already exists; skipping.")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_demo())

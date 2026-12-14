"""Tests for cross-platform customer identity graph, agreement pricing, and tenant isolation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.core.exceptions import ConflictError, NotFoundError
from erp_agent.ports.erp import (
    CustomerCreateRequest,
    CustomerIdentityBindRequest,
    PriceAgreementCreateRequest,
    SKUCreateRequest,
)


@pytest.mark.asyncio
async def test_cross_platform_identity_graph_and_tenant_isolation(
    erp: BuiltInERPConnector,
) -> None:
    cust = await erp.create_customer(
        "tenant_a",
        CustomerCreateRequest(
            customer_code="CUST-001",
            name="李明",
            company_name="明远数码批发",
            tier="vip",
            tier_discount_rate=Decimal("0.90"),
        ),
    )

    # Bind QQ, WeCom, and Feishu accounts to the exact same canonical customer
    await erp.bind_customer_identity(
        "tenant_a",
        cust.id,
        CustomerIdentityBindRequest(
            platform="qq",
            external_user_id="88001122",
            display_name="明远-李总QQ",
        ),
    )
    await erp.bind_customer_identity(
        "tenant_a",
        cust.id,
        CustomerIdentityBindRequest(
            platform="wecom",
            external_user_id="wm_xyz_01",
            external_union_id="union_999",
            display_name="李明@明远",
        ),
    )
    await erp.bind_customer_identity(
        "tenant_a",
        cust.id,
        CustomerIdentityBindRequest(
            platform="feishu",
            external_user_id="ou_feishu_55",
        ),
    )

    from_qq = await erp.resolve_customer_by_identity(
        "tenant_a", platform="qq", external_user_id="88001122"
    )
    from_wecom = await erp.resolve_customer_by_identity(
        "tenant_a", platform="wecom", external_user_id="wm_xyz_01"
    )
    from_feishu = await erp.resolve_customer_by_identity(
        "tenant_a", platform="feishu", external_user_id="ou_feishu_55"
    )

    assert from_qq.id == from_wecom.id == from_feishu.id == cust.id
    assert {i.platform for i in from_qq.identities} == {"qq", "wecom", "feishu"}

    # Cannot steal an external identity already bound to another customer in same tenant
    other = await erp.create_customer(
        "tenant_a",
        CustomerCreateRequest(customer_code="CUST-002", name="王强"),
    )
    with pytest.raises(ConflictError):
        await erp.bind_customer_identity(
            "tenant_a",
            other.id,
            CustomerIdentityBindRequest(platform="qq", external_user_id="88001122"),
        )

    # Strict multi-tenant isolation: tenant_b cannot see tenant_a's customer or identity
    with pytest.raises(NotFoundError):
        await erp.get_customer("tenant_b", cust.id)
    with pytest.raises(NotFoundError):
        await erp.resolve_customer_by_identity(
            "tenant_b", platform="qq", external_user_id="88001122"
        )


@pytest.mark.asyncio
async def test_price_resolution_hierarchy_agreement_vs_tier_vs_list(
    erp: BuiltInERPConnector,
) -> None:
    sku = await erp.create_sku(
        "tenant_a",
        SKUCreateRequest(
            sku_code="SKU-PRO",
            name="Pro Handheld",
            list_price=Decimal("1000.00"),
            cost_price=Decimal("450.00"),
        ),
    )
    vip = await erp.create_customer(
        "tenant_a",
        CustomerCreateRequest(
            customer_code="VIP-1",
            name="大客户A",
            tier="vip",
            tier_discount_rate=Decimal("0.90"),
        ),
    )
    std = await erp.create_customer(
        "tenant_a",
        CustomerCreateRequest(
            customer_code="STD-1",
            name="散客B",
            tier="standard",
            tier_discount_rate=Decimal("1.00"),
        ),
    )

    # 1. Standard customer gets list price
    q_std = await erp.resolve_customer_price(
        "tenant_a", customer_id=std.id, sku_id=sku.id, quantity=2
    )
    assert q_std.price_source == "list"
    assert q_std.unit_price == Decimal("1000.0000")
    assert q_std.line_total == Decimal("2000.0000")

    # 2. VIP without agreement gets tier discount (0.90 * 1000 = 900)
    q_vip_tier = await erp.resolve_customer_price(
        "tenant_a", customer_id=vip.id, sku_id=sku.id, quantity=1
    )
    assert q_vip_tier.price_source == "tier"
    assert q_vip_tier.unit_price == Decimal("900.0000")

    # 3. Add two agreements: base qty>=1 @ 850, bulk qty>=10 @ 780, plus an expired agreement @ 500
    now = datetime.now(UTC)
    ag_base = await erp.create_price_agreement(
        "tenant_a",
        vip.id,
        PriceAgreementCreateRequest(
            sku_id=sku.id,
            agreed_price=Decimal("850.00"),
            min_qty=1,
            priority=100,
        ),
    )
    ag_bulk = await erp.create_price_agreement(
        "tenant_a",
        vip.id,
        PriceAgreementCreateRequest(
            sku_id=sku.id,
            agreed_price=Decimal("780.00"),
            min_qty=10,
            priority=100,
        ),
    )
    await erp.create_price_agreement(
        "tenant_a",
        vip.id,
        PriceAgreementCreateRequest(
            sku_id=sku.id,
            agreed_price=Decimal("500.00"),
            min_qty=1,
            priority=999,
            effective_from=now - timedelta(days=30),
            effective_to=now - timedelta(days=1),
        ),
    )

    q_qty5 = await erp.resolve_customer_price(
        "tenant_a", customer_id=vip.id, sku_id=sku.id, quantity=5, at_time=now
    )
    assert q_qty5.price_source == "agreement"
    assert q_qty5.agreement_id == ag_base.id
    assert q_qty5.unit_price == Decimal("850.0000")

    q_qty10 = await erp.resolve_customer_price(
        "tenant_a", customer_id=vip.id, sku_id=sku.id, quantity=10, at_time=now
    )
    assert q_qty10.price_source == "agreement"
    assert q_qty10.agreement_id == ag_bulk.id
    assert q_qty10.unit_price == Decimal("780.0000")
    assert q_qty10.line_total == Decimal("7800.0000")

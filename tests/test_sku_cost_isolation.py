"""Tests proving structural isolation of SKU cost_price across DTOs, BuiltInERP, and API."""

from __future__ import annotations

from decimal import Decimal

import pytest
from httpx import AsyncClient
from pydantic import ValidationError as PydanticValidationError

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.ports.erp import PublicSKUView, SKUCreateRequest


def test_public_sku_view_structurally_forbids_cost_price() -> None:
    assert "cost_price" not in PublicSKUView.model_fields
    with pytest.raises(PydanticValidationError):
        PublicSKUView(
            id="s1",
            tenant_id="t1",
            sku_code="SKU-1",
            name="Handheld R2",
            unit="pcs",
            list_price=Decimal("1299.00"),
            cost_price=Decimal("680.00"),  # type: ignore[call-arg]
            currency="CNY",
            is_active=True,
            created_at="2026-12-14T00:00:00Z",  # type: ignore[arg-type]
            updated_at="2026-12-14T00:00:00Z",  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_builtin_erp_public_vs_internal_sku_isolation(
    erp: BuiltInERPConnector,
) -> None:
    created = await erp.create_sku(
        "tenant_a",
        SKUCreateRequest(
            sku_code="KT-R2-MG",
            name="KT Pocket R2 Magnesium Edition",
            category="handheld",
            list_price=Decimal("1599.00"),
            cost_price=Decimal("742.50"),
        ),
    )
    assert created.cost_price == Decimal("742.50")

    public_one = await erp.get_public_sku("tenant_a", created.id)
    assert "cost_price" not in public_one.model_dump()
    assert public_one.list_price == Decimal("1599.0000")

    public_list = await erp.list_public_skus("tenant_a", search="Magnesium")
    assert len(public_list) == 1
    assert "cost_price" not in public_list[0].model_dump()

    internal_one = await erp.get_internal_sku("tenant_a", created.id)
    assert internal_one.cost_price == Decimal("742.5000")


@pytest.mark.asyncio
async def test_api_public_sku_strips_cost_and_internal_requires_auth(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
) -> None:
    resp = await api_client.post(
        "/api/v1/skus",
        headers=internal_headers,
        json={
            "sku_code": "KT-R2-PL",
            "name": "KT Pocket R2 Plastic Edition",
            "list_price": "1199.00",
            "cost_price": "510.00",
        },
    )
    assert resp.status_code == 201
    sku_id = resp.json()["id"]

    # Public endpoint works without internal API key and NEVER returns cost_price
    pub_resp = await api_client.get(
        f"/api/v1/skus/public/{sku_id}",
        headers={"X-Tenant-ID": "tenant_alpha"},
    )
    assert pub_resp.status_code == 200
    assert "cost_price" not in pub_resp.json()
    assert Decimal(pub_resp.json()["list_price"]) == Decimal("1199.00")

    # Internal endpoint rejects missing/wrong key
    unauth_resp = await api_client.get(
        f"/api/v1/skus/internal/{sku_id}",
        headers={"X-Tenant-ID": "tenant_alpha"},
    )
    assert unauth_resp.status_code == 401

    # Internal endpoint succeeds with valid key and returns cost_price
    auth_resp = await api_client.get(
        f"/api/v1/skus/internal/{sku_id}",
        headers=internal_headers,
    )
    assert auth_resp.status_code == 200
    assert Decimal(auth_resp.json()["cost_price"]) == Decimal("510.00")

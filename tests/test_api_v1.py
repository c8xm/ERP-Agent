"""End-to-end FastAPI v1 integration tests."""

from __future__ import annotations

from decimal import Decimal

import pytest
from httpx import AsyncClient

from erp_agent.core.config import get_settings


@pytest.mark.asyncio
async def test_api_v1_end_to_end_commerce_flow(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
) -> None:
    tenant_headers = {"X-Tenant-ID": "tenant_alpha"}

    # 1. Health & Readiness & Pluggable Connectors
    assert (await api_client.get("/api/v1/health")).status_code == 200
    assert (await api_client.get("/api/v1/ready")).status_code == 200

    erp_providers = (await api_client.get("/api/v1/connectors/erp")).json()
    assert any(p["provider_key"] == "builtin" for p in erp_providers)

    channels = (await api_client.get("/api/v1/connectors/channels")).json()
    assert "langbot_proxy" in channels

    # 2. Warehouse + SKU
    wh = (
        await api_client.post(
            "/api/v1/warehouses",
            headers=internal_headers,
            json={"code": "SZ-MAIN", "name": "Shenzhen Hub", "is_default": True},
        )
    ).json()

    sku = (
        await api_client.post(
            "/api/v1/skus",
            headers=internal_headers,
            json={
                "sku_code": "KTP-R2",
                "name": "KT Pocket R2",
                "list_price": "1399.00",
                "cost_price": "699.00",
            },
        )
    ).json()

    # 3. Inbound stock
    snap = (
        await api_client.post(
            "/api/v1/inventory/inbound",
            headers=internal_headers,
            json={
                "warehouse_id": wh["id"],
                "sku_id": sku["id"],
                "quantity": 15,
                "idempotency_key": "api-in-1",
            },
        )
    ).json()
    assert snap["available_qty"] == 15

    # 4. Customer + Cross-platform identity + Price agreement + Quote
    cust = (
        await api_client.post(
            "/api/v1/customers",
            headers=tenant_headers,
            json={"customer_code": "B2B-88", "name": "渠道商陈总", "tier": "partner"},
        )
    ).json()

    bind_resp = await api_client.post(
        f"/api/v1/customers/{cust['id']}/identities",
        headers=tenant_headers,
        json={"platform": "qq", "external_user_id": "299887766", "display_name": "陈总QQ"},
    )
    assert bind_resp.status_code == 201

    resolved = (
        await api_client.get(
            "/api/v1/customers/resolve-identity",
            headers=tenant_headers,
            params={"platform": "qq", "external_user_id": "299887766"},
        )
    ).json()
    assert resolved["id"] == cust["id"]

    await api_client.post(
        f"/api/v1/customers/{cust['id']}/agreements",
        headers=internal_headers,
        json={"sku_id": sku["id"], "agreed_price": "1150.00", "min_qty": 3},
    )

    quote = (
        await api_client.get(
            f"/api/v1/customers/{cust['id']}/quote",
            headers=tenant_headers,
            params={"sku_id": sku["id"], "quantity": 3},
        )
    ).json()
    assert quote["price_source"] == "agreement"
    assert Decimal(quote["unit_price"]) == Decimal("1150.00")

    # 5. Create order -> pay -> ship with SN + photo -> reconcile
    order = (
        await api_client.post(
            "/api/v1/orders",
            headers=tenant_headers,
            json={
                "customer_id": cust["id"],
                "channel_platform": "qq",
                "idempotency_key": "api-ord-1",
                "items": [{"sku_id": sku["id"], "warehouse_id": wh["id"], "quantity": 3}],
            },
        )
    ).json()
    assert Decimal(order["total_amount"]) == Decimal("3450.00")

    paid = (
        await api_client.post(
            f"/api/v1/orders/{order['id']}/transition",
            headers=tenant_headers,
            json={"target_status": "paid", "reason": "WeChat Pay confirmed"},
        )
    ).json()
    assert paid["status"] == "paid"

    shipment = (
        await api_client.post(
            f"/api/v1/orders/{order['id']}/shipments",
            headers=internal_headers,
            json={
                "carrier": "SF",
                "tracking_number": "SF999888777",
                "package_no": 1,
                "packing_photo_urls": ["s3://erp-packing-photos/api-ord-1.jpg"],
                "items": [
                    {
                        "order_item_id": order["items"][0]["id"],
                        "quantity": 3,
                        "serial_numbers": ["SN1", "SN2", "SN3"],
                    }
                ],
            },
        )
    ).json()
    assert shipment["tracking_number"] == "SF999888777"

    reconcile = (
        await api_client.get("/api/v1/inventory/reconcile", headers=internal_headers)
    ).json()
    assert reconcile["is_consistent"] is True

    # 6. LangBot dumb proxy webhook check
    settings = get_settings()
    bad_wh = await api_client.post(
        "/api/v1/channels/langbot/webhook",
        headers={"X-Webhook-Secret": "invalid"},
        json={"message_id": "1", "conversation_id": "c", "sender_id": "u"},
    )
    assert bad_wh.status_code == 401

    ok_wh = await api_client.post(
        "/api/v1/channels/langbot/webhook",
        headers={"X-Webhook-Secret": settings.langbot_webhook_secret},
        json={
            "tenant_id": "tenant_alpha",
            "platform": "qq",
            "message_id": "m-101",
            "conversation_id": "dm-299887766",
            "sender_id": "299887766",
            "text": "我的货发了吗？",
        },
    )
    assert ok_wh.status_code == 200
    assert ok_wh.json()["platform"] == "qq"

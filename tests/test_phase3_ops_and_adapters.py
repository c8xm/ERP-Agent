"""Phase 3 tests: Packing photo upload, knowledge review CRUD, dashboard KPIs, WeCom & Odoo."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from erp_agent.adapters.channels.wecom import compute_wecom_signature
from erp_agent.adapters.erp.odoo import OdooERPConnector
from erp_agent.core.config import get_settings
from erp_agent.ports.erp import OrderStatus


@pytest.mark.asyncio
async def test_packing_photo_upload_and_retrieval_and_dashboard_overview(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MEDIA_LOCAL_DIR", str(tmp_path / "media"))
    get_settings.cache_clear()
    try:
        # 1. Reject unsupported MIME type
        bad_resp = await api_client.post(
            "/api/v1/media/packing-photos",
            headers=internal_headers,
            files={"file": ("note.txt", b"not-an-image", "text/plain")},
        )
        assert bad_resp.status_code == 422

        # 2. Upload valid PNG packing photo
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        up_resp = await api_client.post(
            "/api/v1/media/packing-photos",
            headers=internal_headers,
            files={"file": ("box1.png", png_bytes, "image/png")},
            data={"order_ref": "ORD123"},
        )
        assert up_resp.status_code == 201
        uploaded = up_resp.json()
        assert uploaded["tenant_id"] == "tenant_alpha"
        assert uploaded["size_bytes"] == len(png_bytes)
        assert uploaded["url"].startswith("/api/v1/media/files/tenant_alpha/")

        # 3. Fetch stored image back
        get_resp = await api_client.get(uploaded["url"])
        assert get_resp.status_code == 200
        assert get_resp.content == png_bytes
        assert get_resp.headers["content-type"] == "image/png"

        # 4. Dashboard overview includes live KPIs + builtin/odoo + langbot_proxy/wecom
        ov_resp = await api_client.get("/api/v1/dashboard/overview", headers=internal_headers)
        assert ov_resp.status_code == 200
        ov = ov_resp.json()
        assert ov["tenant_id"] == "tenant_alpha"
        provider_keys = {p["provider_key"] for p in ov["erp_providers"]}
        assert {"builtin", "odoo"}.issubset(provider_keys)
        assert {"langbot_proxy", "wecom"}.issubset(set(ov["channel_adapters"]))
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_knowledge_review_crud_and_pii_re_redaction(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
) -> None:
    created = (
        await api_client.post(
            "/api/v1/knowledge/documents",
            headers=internal_headers,
            json={
                "title": "退换货规则",
                "content": "未拆封支持 7 天无理由退换货。",
                "category": "policy",
            },
        )
    ).json()
    doc_id = created["id"]

    # List documents
    docs = (await api_client.get("/api/v1/knowledge/documents", headers=internal_headers)).json()
    assert any(d["id"] == doc_id for d in docs)

    # Review & edit document with PII -> auto-redacted & still searchable
    updated = (
        await api_client.patch(
            f"/api/v1/knowledge/documents/{doc_id}",
            headers=internal_headers,
            json={
                "content": "7 天无理由退换，售后联系电话 13800138000 不直接对外展示。",
                "is_active": True,
            },
        )
    ).json()
    assert "13800138000" not in updated["content"]
    assert "[PHONE]" in updated["content"]

    # Deactivate document -> disappears from live RAG search
    deactivated = (
        await api_client.patch(
            f"/api/v1/knowledge/documents/{doc_id}",
            headers=internal_headers,
            json={"is_active": False},
        )
    ).json()
    assert deactivated["is_active"] is False

    hits = (
        await api_client.get(
            "/api/v1/knowledge/search",
            headers={"X-Tenant-ID": "tenant_alpha"},
            params={"query": "退换货规则"},
        )
    ).json()
    assert hits == []

    # Delete document cleanly
    del_resp = await api_client.delete(
        f"/api/v1/knowledge/documents/{doc_id}",
        headers=internal_headers,
    )
    assert del_resp.status_code == 204


@pytest.mark.asyncio
async def test_wecom_external_channel_adapter_signature_and_auto_reply(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
) -> None:
    settings = get_settings()
    await api_client.post(
        "/api/v1/knowledge/documents",
        headers=internal_headers,
        json={
            "title": "企微专属开票政策",
            "content": "企业微信渠道采购支持开具 13% 增值税专用发票。",
            "category": "policy",
        },
    )

    payload = {
        "TenantId": "tenant_alpha",
        "MsgId": "wc-msg-001",
        "ExternalUserID": "wm_buyer_88",
        "OpenKfId": "kf_main_01",
        "Content": "请问企业微信采购可以开增值税发票吗？",
    }
    raw_body = json.dumps(payload).encode("utf-8")
    ts = "1734160000"
    nonce = "abc987"
    sig = compute_wecom_signature(settings.wecom_token, ts, nonce, raw_body.decode("utf-8"))

    # Invalid signature rejected
    bad = await api_client.post(
        "/api/v1/channels/wecom/events?immediate=true",
        headers={
            "Content-Type": "application/json",
            "X-WeCom-Signature": "deadbeef",
            "X-WeCom-Timestamp": ts,
            "X-WeCom-Nonce": nonce,
        },
        content=raw_body,
    )
    assert bad.status_code == 401

    # Valid SHA1 signature -> CSAgent auto-replies via WeCom adapter
    ok = await api_client.post(
        "/api/v1/channels/wecom/events?immediate=true",
        headers={
            "Content-Type": "application/json",
            "X-WeCom-Signature": sig,
            "X-WeCom-Timestamp": ts,
            "X-WeCom-Nonce": nonce,
        },
        content=raw_body,
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["status"] == "replied"
    assert "增值税" in body["reply_text"]


@pytest.mark.asyncio
async def test_odoo_external_erp_connector_cost_isolation_and_mappings() -> None:
    recorded_calls: list[tuple[str, str, list[Any], dict[str, Any]]] = []

    async def _fake_odoo_rpc(
        model: str, method: str, args: list[Any], kwargs: dict[str, Any]
    ) -> Any:
        recorded_calls.append((model, method, args, kwargs))
        if model == "product.product" and method == "search_read":
            fields = kwargs.get("fields", [])
            row: dict[str, Any] = {
                "id": 101,
                "default_code": "ODOO-R2",
                "name": "KT R2 Odoo Synced",
                "list_price": 1599.0,
                "active": True,
            }
            if "standard_price" in fields:
                row["standard_price"] = 680.0
            return [row]
        if model == "stock.quant" and method == "search_read":
            return [{"quantity": 40, "reserved_quantity": 5}]
        if model == "sale.order" and method == "search_read":
            return [
                {
                    "id": 501,
                    "name": "SO0501",
                    "partner_id": [7, "Acme"],
                    "state": "sale",
                    "amount_total": 3198.0,
                }
            ]
        return []

    odoo = OdooERPConnector(rpc_caller=_fake_odoo_rpc)

    # Public SKU query NEVER requests Odoo's `standard_price` (cost)
    pub = await odoo.get_public_sku("tenant_odoo", "101")
    assert pub.sku_code == "ODOO-R2"
    assert "cost_price" not in pub.model_dump()
    assert "standard_price" not in recorded_calls[-1][3]["fields"]

    # Internal SKU query explicitly requests `standard_price`
    internal = await odoo.get_internal_sku("tenant_odoo", "101")
    assert internal.cost_price == Decimal("680.0")
    assert "standard_price" in recorded_calls[-1][3]["fields"]

    # Stock snapshot aggregates stock.quant cleanly
    snap = await odoo.get_stock_snapshot("tenant_odoo", warehouse_id="1", sku_id="101")
    assert (snap.on_hand_qty, snap.reserved_qty, snap.available_qty) == (40, 5, 35)

    # Order mapping translates Odoo `sale` -> `OrderStatus.PAID`
    order = await odoo.get_order("tenant_odoo", "501")
    assert order.order_no == "SO0501"
    assert order.status == OrderStatus.PAID
    assert order.total_amount == Decimal("3198.0")

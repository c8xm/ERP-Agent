"""Tests for LangGraph CSAgent (cost-safe omnichannel) & OpsAgent (native interrupt approval)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_cs_agent_resolves_qq_customer_agreement_price_and_never_leaks_cost(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
) -> None:
    tenant_headers = {"X-Tenant-ID": "tenant_alpha"}

    wh = (
        await api_client.post(
            "/api/v1/warehouses",
            headers=internal_headers,
            json={"code": "SZ-CS", "name": "深圳总仓", "is_default": True},
        )
    ).json()
    sku = (
        await api_client.post(
            "/api/v1/skus",
            headers=internal_headers,
            json={
                "sku_code": "KTP-R2",
                "name": "KTPocket R2 镁合金版",
                "list_price": "1599.00",
                "cost_price": "712.34",
            },
        )
    ).json()
    await api_client.post(
        "/api/v1/inventory/inbound",
        headers=internal_headers,
        json={
            "warehouse_id": wh["id"],
            "sku_id": sku["id"],
            "quantity": 25,
            "idempotency_key": "cs-in-25",
        },
    )

    cust = (
        await api_client.post(
            "/api/v1/customers",
            headers=tenant_headers,
            json={"customer_code": "VIP-QQ", "name": "赵总", "tier": "vip"},
        )
    ).json()
    await api_client.post(
        f"/api/v1/customers/{cust['id']}/identities",
        headers=tenant_headers,
        json={"platform": "qq", "external_user_id": "55667788"},
    )
    await api_client.post(
        f"/api/v1/customers/{cust['id']}/agreements",
        headers=internal_headers,
        json={"sku_id": sku["id"], "agreed_price": "1320.00", "min_qty": 1},
    )

    # Seed static FAQ knowledge
    await api_client.post(
        "/api/v1/knowledge/documents",
        headers=internal_headers,
        json={
            "title": "KTPocket R2 保修政策",
            "content": "KTPocket R2 主机享受 1 年官方质保，7 天无理由退换。",
            "category": "policy",
        },
    )

    # Ask CSAgent as QQ user 55667788 about stock & quote
    resp = await api_client.post(
        "/api/v1/agents/cs/chat",
        headers=tenant_headers,
        json={
            "platform": "qq",
            "external_user_id": "55667788",
            "text": "KTP-R2 现在还有多少现货？老客户什么价格？",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["customer_id"] == cust["id"]
    assert "25" in body["reply_text"]
    assert "1320" in body["reply_text"]
    assert "712.34" not in body["reply_text"]
    assert "cost_price" not in body["reply_text"]
    assert "resolve_customer_identity" in body["tools_called"]
    assert "check_stock_availability" in body["tools_called"]
    assert "quote_customer_price" in body["tools_called"]


@pytest.mark.asyncio
async def test_ops_agent_langgraph_interrupt_approve_and_reject_flow(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
) -> None:
    wh = (
        await api_client.post(
            "/api/v1/warehouses",
            headers=internal_headers,
            json={"code": "WH-OPS", "name": "Ops Warehouse"},
        )
    ).json()
    sku = (
        await api_client.post(
            "/api/v1/skus",
            headers=internal_headers,
            json={
                "sku_code": "OPS-SKU",
                "name": "Ops Device",
                "list_price": "999.00",
                "cost_price": "400.00",
            },
        )
    ).json()

    # 1. Submit L2 inbound_stock -> MUST pause at LangGraph interrupt()
    submit_resp = await api_client.post(
        "/api/v1/agents/ops/actions",
        headers=internal_headers,
        json={
            "tool_name": "inbound_stock",
            "requested_by": "ops_bot",
            "arguments": {
                "warehouse_id": wh["id"],
                "sku_id": sku["id"],
                "quantity": 30,
                "idempotency_key": "ops-int-30",
            },
        },
    )
    assert submit_resp.status_code == 200
    pending = submit_resp.json()
    assert pending["status"] == "pending_approval"
    assert pending["interrupt_payload"]["type"] == "ops_human_approval_required"
    thread_id = pending["thread_id"]

    # Stock MUST NOT have changed before approval
    snap_before = await api_client.get(
        "/api/v1/inventory/snapshot",
        headers=internal_headers,
        params={"warehouse_id": wh["id"], "sku_id": sku["id"]},
    )
    assert snap_before.status_code == 404

    # 2. Human operator approves -> LangGraph Command(resume=...) executes inbound_stock
    approve_resp = await api_client.post(
        f"/api/v1/agents/ops/approvals/{thread_id}/resume",
        headers=internal_headers,
        json={"approved": True, "decided_by": "boss_chen", "note": "Verified PO#1001"},
    )
    assert approve_resp.status_code == 200
    executed = approve_resp.json()
    assert executed["status"] == "executed"
    assert executed["result"]["on_hand_qty"] == 30

    # Verify DB stock updated
    snap_after = (
        await api_client.get(
            "/api/v1/inventory/snapshot",
            headers=internal_headers,
            params={"warehouse_id": wh["id"], "sku_id": sku["id"]},
        )
    ).json()
    assert snap_after["available_qty"] == 30

    # 3. Submit another L2 inbound_stock and REJECT -> stock stays 30
    submit_2 = (
        await api_client.post(
            "/api/v1/agents/ops/actions",
            headers=internal_headers,
            json={
                "tool_name": "inbound_stock",
                "arguments": {
                    "warehouse_id": wh["id"],
                    "sku_id": sku["id"],
                    "quantity": 500,
                    "idempotency_key": "ops-int-500-bad",
                },
            },
        )
    ).json()
    assert submit_2["status"] == "pending_approval"

    reject_resp = (
        await api_client.post(
            f"/api/v1/agents/ops/approvals/{submit_2['thread_id']}/resume",
            headers=internal_headers,
            json={"approved": False, "decided_by": "boss_chen", "note": "Wrong quantity"},
        )
    ).json()
    assert reject_resp["status"] == "rejected"
    assert reject_resp["result"] is None

    snap_unchanged = (
        await api_client.get(
            "/api/v1/inventory/snapshot",
            headers=internal_headers,
            params={"warehouse_id": wh["id"], "sku_id": sku["id"]},
        )
    ).json()
    assert snap_unchanged["available_qty"] == 30

    # 4. Read-only L2 reconcile_inventory auto-executes without pausing
    rec_resp = (
        await api_client.post(
            "/api/v1/agents/ops/actions",
            headers=internal_headers,
            json={"tool_name": "reconcile_inventory", "arguments": {}},
        )
    ).json()
    assert rec_resp["status"] == "executed"
    assert rec_resp["result"]["is_consistent"] is True

"""Tests for Streamable HTTP MCP Server (11 L0/L1/L2 tools, RBAC, SSE, and zero cost leak)."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_mcp_streamable_http_11_tools_and_rbac_boundaries(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
) -> None:
    cs_headers = {"X-Tenant-ID": "tenant_alpha", "X-MCP-Role": "cs"}
    ops_headers = {**internal_headers, "X-MCP-Role": "ops"}

    # 1. Initialize handshake (JSON & SSE)
    init_resp = await api_client.post(
        "/mcp",
        headers=cs_headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert init_resp.status_code == 200
    assert init_resp.headers["mcp-protocol-version"] == "2025-03-26"
    assert init_resp.json()["result"]["serverInfo"]["role"] == "cs"

    sse_resp = await api_client.post(
        "/mcp",
        headers={**cs_headers, "Accept": "text/event-stream"},
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
    )
    assert sse_resp.status_code == 200
    assert "text/event-stream" in sse_resp.headers["content-type"]
    assert "event: message" in sse_resp.text

    # 2. CS role sees exactly 8 tools (7 L0 + 1 L1), zero L2 tools
    cs_list = (
        await api_client.post(
            "/mcp",
            headers=cs_headers,
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        )
    ).json()["result"]["tools"]
    assert len(cs_list) == 8
    assert all(t["annotations"]["tier"] in {"L0", "L1"} for t in cs_list)

    # 3. OPS role without X-Internal-API-Key rejected with 401
    bad_ops = await api_client.post(
        "/mcp",
        headers={"X-Tenant-ID": "tenant_alpha", "X-MCP-Role": "ops"},
        json={"jsonrpc": "2.0", "id": 4, "method": "tools/list"},
    )
    assert bad_ops.status_code == 401

    # 4. OPS role with valid internal key sees all 11 tools (7 L0 + 1 L1 + 3 L2)
    ops_list = (
        await api_client.post(
            "/mcp",
            headers=ops_headers,
            json={"jsonrpc": "2.0", "id": 5, "method": "tools/list"},
        )
    ).json()["result"]["tools"]
    assert len(ops_list) == 11
    tiers = [t["annotations"]["tier"] for t in ops_list]
    assert (tiers.count("L0"), tiers.count("L1"), tiers.count("L2")) == (7, 1, 3)

    # 5. Seed warehouse + SKU + customer, then invoke L0/L1/L2 tools via /mcp
    wh = (
        await api_client.post(
            "/api/v1/warehouses",
            headers=internal_headers,
            json={"code": "WH-MCP", "name": "MCP Warehouse", "is_default": True},
        )
    ).json()
    sku = (
        await api_client.post(
            "/api/v1/skus",
            headers=internal_headers,
            json={
                "sku_code": "R2-MCP",
                "name": "KT R2 MCP Edition",
                "list_price": "1499.00",
                "cost_price": "650.00",
            },
        )
    ).json()
    cust = (
        await api_client.post(
            "/api/v1/customers",
            headers={"X-Tenant-ID": "tenant_alpha"},
            json={"customer_code": "MCP-C1", "name": "MCP Buyer"},
        )
    ).json()

    # CS role is FORBIDDEN from invoking L2 inbound_stock
    blocked = (
        await api_client.post(
            "/mcp",
            headers=cs_headers,
            json={
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "inbound_stock",
                    "arguments": {
                        "warehouse_id": wh["id"],
                        "sku_id": sku["id"],
                        "quantity": 10,
                        "idempotency_key": "mcp-blocked-1",
                    },
                },
            },
        )
    ).json()["result"]
    assert blocked["isError"] is True
    assert blocked["structuredContent"]["error_code"] == "FORBIDDEN"

    # OPS role executes L2 inbound_stock successfully
    inbound_ok = (
        await api_client.post(
            "/mcp",
            headers=ops_headers,
            json={
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "inbound_stock",
                    "arguments": {
                        "warehouse_id": wh["id"],
                        "sku_id": sku["id"],
                        "quantity": 12,
                        "idempotency_key": "mcp-in-12",
                    },
                },
            },
        )
    ).json()["result"]
    assert inbound_ok["isError"] is False
    assert inbound_ok["structuredContent"]["available_qty"] == 12

    # CS role calls L0 search_public_skus -> zero cost_price anywhere
    sku_res = (
        await api_client.post(
            "/mcp",
            headers=cs_headers,
            json={
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {"name": "search_public_skus", "arguments": {"search": "R2-MCP"}},
            },
        )
    ).json()["result"]
    assert sku_res["isError"] is False
    assert "cost_price" not in json.dumps(sku_res)

    # CS role calls L1 create_draft_order
    draft_res = (
        await api_client.post(
            "/mcp",
            headers=cs_headers,
            json={
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {
                    "name": "create_draft_order",
                    "arguments": {
                        "customer_id": cust["id"],
                        "channel_platform": "qq",
                        "idempotency_key": "mcp-ord-1",
                        "items": [{"sku_id": sku["id"], "warehouse_id": wh["id"], "quantity": 2}],
                    },
                },
            },
        )
    ).json()["result"]
    assert draft_res["isError"] is False
    assert Decimal(draft_res["structuredContent"]["total_amount"]) == Decimal("2998.00")

    # OPS role calls L2 reconcile_inventory -> 100% consistent
    rec_res = (
        await api_client.post(
            "/mcp",
            headers=ops_headers,
            json={
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "reconcile_inventory", "arguments": {}},
            },
        )
    ).json()["result"]
    assert rec_res["isError"] is False
    assert rec_res["structuredContent"]["is_consistent"] is True

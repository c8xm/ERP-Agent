---
name: erp-agent
description: >-
  Omnichannel + Multi-ERP AI Commerce Hub skill (QQ/WeCom/Feishu/DingTalk + BuiltInERP).
  Use when handling customer inquiries, checking real-time stock, resolving cross-platform
  customer agreement pricing, querying split-package shipments (tracking/SN/packing photos),
  or submitting human-approved L2 warehouse inbound/shipment operations via MCP.
---

# ERP-Agent Omnichannel & ERP Operations Skill

This skill connects any MCP-capable agent (Antigravity, Claude Code, Cursor, OpenClaw, or
LangGraph `CSAgent`/`OpsAgent`) to the **ERP-Agent Streamable HTTP MCP Server** (`/mcp`).

## Mandatory Security & Data-Separation Rules

1. **Zero Cost-Price Leakage**:
   - External/CS sessions MUST connect with header `X-MCP-Role: cs`.
   - Never mention, infer, or quote procurement `cost_price`. All L0/L1 tools structurally
     omit `cost_price`.
2. **Static vs. Dynamic Separation**:
   - **Dynamic truth** (live stock counts, customer contract quotes, order & tracking status):
     ALWAYS call live L0 MCP tools (`check_stock_availability`, `quote_customer_price`,
     `query_order_status`). NEVER answer from memory or static RAG.
   - **Static knowledge** (warranty, return policy, product specs, troubleshooting):
     Call `search_static_knowledge` (L0), which searches PII-redacted static FAQs.
3. **Human Takeover Silence Guard (QQ / Omnichannel)**:
   - Inbound QQ messages from LangBot + NapCatQQ flow through `POST /api/v1/channels/langbot/events`.
   - Rapid bursts are aggregated over a **2.5s debounce window**.
   - Whenever a human agent replies (`is_from_human_agent: true`), AI auto-replies are
     silenced for **30 minutes (1800s)** automatically. Never bypass this guard.
4. **Human-in-the-Loop L2 Operations**:
   - Mutating warehouse tools (`inbound_stock`, `create_split_shipment`) are **L2** and MUST
     be submitted via `POST /api/v1/agents/ops/actions` (which pauses at LangGraph `interrupt()`)
     and resumed only after explicit operator approval via
     `POST /api/v1/agents/ops/approvals/{thread_id}/resume`.

## Available 11 MCP Tools (`/mcp`)

### L0 — Read-Only Public / Customer-Safe (Available to `cs` & `ops`)
- `search_public_skus(search?, active_only?)`
- `get_public_sku(sku_id)`
- `check_stock_availability(warehouse_id, sku_id)`
- `resolve_customer_identity(platform, external_user_id)`
- `quote_customer_price(customer_id, sku_id, quantity)`
- `query_order_status(order_id?, customer_id?)`
- `search_static_knowledge(query, category?, top_k?)`

### L1 — Reversible Customer Action (Available to `cs` & `ops`)
- `create_draft_order(customer_id, channel_platform, idempotency_key, items, notes?)`

### L2 — Internal Operations (Requires `X-MCP-Role: ops` + `X-Internal-API-Key`)
- `inbound_stock(warehouse_id, sku_id, quantity, idempotency_key, operator?, note?)`
- `create_split_shipment(order_id, carrier, tracking_number, items, package_no?, packing_photo_urls?)`
- `reconcile_inventory()`

## Standard Customer Service Workflow (QQ / IM)

1. Call `resolve_customer_identity(platform, external_user_id)` first to identify returning VIPs.
2. For product/stock/quote questions: call `search_public_skus` -> `check_stock_availability` ->
   `quote_customer_price` (honors negotiated agreement price automatically).
3. For order/shipping questions: call `query_order_status` and share carrier, tracking number,
   package breakdown, and packing photo links when present.
4. For policy/spec questions: call `search_static_knowledge`.
5. Reply concisely in the customer's language with grounded facts only.

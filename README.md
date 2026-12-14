# ERP-Agent (v3 Omnichannel + Multi-ERP Pluggable AI Commerce Hub)

Industrial-grade, native multi-tenant (`tenant_id`) hexagonal architecture unifying omnichannel customer messaging (QQ / WeCom / WeChat / Feishu / DingTalk / E-commerce via Apache-2.0 LangBot + NapCatQQ dumb channel proxies) with pluggable ERP backends (`BuiltInERP`, Jushuitan, Wangdiantong, Kingdee, Yonyou, Odoo).

## Architecture Overview

- **Hexagonal Ports & Adapters**:
  - Inbound channels implement `BaseChannelAdapter` (`erp_agent.ports.channel`)
  - Outbound ERP backends implement `BaseERPConnector` (`erp_agent.ports.erp`)
  - Runtime discovery & zero-refactor extensibility via `ChannelRegistry` & `ERPConnectorRegistry`
- **Native Multi-Tenancy**: Every business table carries `tenant_id`, included in composite unique constraints, indexes, and query filters.
- **BuiltInERP (Phase 1)**:
  - **Cross-Platform Customer Identity Graph**: `customer_identities` links external platform accounts (`qq`, `wecom`, `wechat`, `feishu`, `dingtalk`, `ecommerce`, etc.) to one canonical `Customer`, with priority-based `customer_price_agreements`.
  - **Structural Cost-Price Isolation**: Public queries (`PublicSKUView` + SQL view `v_public_skus`) never select or serialize `cost_price`. Internal cost endpoints require explicit internal auth (`X-Internal-API-Key`).
  - **Immutable Double-Entry Inventory Engine**: `inventory_balances` (row lock + optimistic `version` lock + DB `CHECK` constraints) paired with append-only `inventory_ledger` (ORM + DB trigger immutability, `idempotency_key` deduplication, and `reconcile_inventory` drift verification).
  - **Order State Machine & Split-Package Shipments**: Strict `OrderStatus` FSM tied to inventory reserve/commit/release, supporting multi-package shipments with `carrier`, `tracking_number`, `serial_numbers` (SNs), and `packing_photo_urls` (MinIO).
- **AI Hub & Automation (Phase 2)**:
  - **Streamable HTTP MCP Server (`/mcp`)**: 11 tiered tools (7 L0 read-only, 1 L1 customer draft order, 3 L2 internal ops) with strict `X-MCP-Role` (`cs` vs `ops`) isolation.
  - **LangGraph Dual Agents**: External `CSAgent` (L0/L1 only, zero `cost_price` exposure) + internal `OpsAgent` (native LangGraph `interrupt()` human-in-the-loop approval for L2 writes).
  - **QQ / Omnichannel Auto-Reply Guards**: 2.5s sliding-window message debounce + 30-minute auto-silence whenever a human agent intervenes (`POST /api/v1/channels/langbot/events`).
  - **Offline Self-Learning & Static/Dynamic RAG**: Automatic PII redaction + static-only FAQ distillation from conversations and human edits into `knowledge_documents` (pgvector HNSW on PostgreSQL 16).
  - **Agent Skill & Plugin Bundle**: Mountable `.agents/skills/erp-agent/SKILL.md` + `plugins/erp-agent/plugin.json` (`mcp_config.json`) for Antigravity, Claude Code, Cursor, or OpenClaw.
- **Ops Console & External Adapters (Phase 3)**:
  - **Next.js 15 Operations Console (`web/`)**: Live KPI overview & ledger reconciliation, LangGraph L2 Approval Workbench (`interrupt()`), split-package shipment & packing photo upload, knowledge base review/audit UI, and CSAgent simulator.
  - **Packing Photo Media API**: Tenant-isolated JPEG/PNG/WebP upload & retrieval (`/api/v1/media/packing-photos`).
  - **First External Channel & ERP Adapters**: WeCom (企业微信, `wecom`) SHA1-verified webhook adapter (`/api/v1/channels/wecom/events`) + Odoo JSON-RPC external ERP connector (`odoo`, structurally stripping `standard_price` on public queries).

## Quick Start

```bash
cp .env.example .env

# Core stack (PostgreSQL 16 pgvector + Redis 7 + MinIO + FastAPI API)
docker compose up -d

# Include optional QQ dumb channel proxy (LangBot + NapCatQQ)
docker compose --profile qq up -d

# Include daily AES-256 encrypted PostgreSQL backup sidecar
docker compose --profile backup up -d
```

## Development & Verification

```bash
uv sync --python 3.12
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

To run the test suite (including the 50-concurrency anti-overselling stress test) against PostgreSQL 16:

```bash
TEST_DATABASE_URL="postgresql+asyncpg://erp_agent:password@localhost:5432/erp_agent_test" uv run pytest
```

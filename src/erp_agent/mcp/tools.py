"""11 tiered MCP tools (L0 read-only, L1 customer-safe draft, L2 internal ops write).

Security boundaries:
- L0 & L1 tools NEVER access or return SKU `cost_price`.
- `cs` role (CSAgent / external omnichannel MCP clients) can only list and call L0 + L1 (8 tools).
- `ops` role (OpsAgent / internal MCP clients) can list and call L0 + L1 + L2 (11 tools).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.core.exceptions import ForbiddenError, NotFoundError
from erp_agent.learning.rag_store import KnowledgeRAGStore
from erp_agent.ports.erp import (
    BaseERPConnector,
    InventoryMovementRequest,
    OrderCreateRequest,
    OrderItemCreateRequest,
    ShipmentCreateRequest,
    ShipmentItemCreateRequest,
)


class ToolTier(StrEnum):
    L0 = "L0"  # Read-only public / customer-safe
    L1 = "L1"  # Low-risk reversible customer action (e.g. draft order)
    L2 = (
        "L2"  # High-risk internal ops write/audit (requires ops auth + OpsAgent interrupt approval)
    )


class MCPRole(StrEnum):
    CS = "cs"
    OPS = "ops"


@dataclass(frozen=True)
class MCPToolSpec:
    name: str
    tier: ToolTier
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], Awaitable[Any]]


def _serialize_result(data: Any) -> Any:
    if hasattr(data, "model_dump"):
        return json.loads(data.model_dump_json())
    if isinstance(data, list):
        return [_serialize_result(item) for item in data]
    if isinstance(data, dict):
        return {k: _serialize_result(v) for k, v in data.items()}
    if isinstance(data, Decimal):
        return str(data)
    return data


class ERPMCPToolbox:
    """Binds all 11 L0/L1/L2 MCP tools to a tenant-scoped ERP connector & RAG store."""

    def __init__(
        self,
        *,
        tenant_id: str,
        erp: BaseERPConnector,
        session: AsyncSession,
    ) -> None:
        self._tenant_id = tenant_id
        self._erp = erp
        self._rag = KnowledgeRAGStore(session)
        self._tools: dict[str, MCPToolSpec] = {t.name: t for t in self._build_specs()}

    def list_tools(self, *, role: MCPRole) -> list[dict[str, Any]]:
        allowed_tiers = (
            {ToolTier.L0, ToolTier.L1}
            if role == MCPRole.CS
            else {
                ToolTier.L0,
                ToolTier.L1,
                ToolTier.L2,
            }
        )
        return [
            {
                "name": spec.name,
                "description": f"[{spec.tier.value}] {spec.description}",
                "inputSchema": spec.input_schema,
                "annotations": {
                    "tier": spec.tier.value,
                    "readOnlyHint": spec.tier == ToolTier.L0,
                    "destructiveHint": spec.tier == ToolTier.L2,
                },
            }
            for spec in self._tools.values()
            if spec.tier in allowed_tiers
        ]

    def get_tool_tier(self, tool_name: str) -> ToolTier:
        spec = self._tools.get(tool_name)
        if spec is None:
            raise NotFoundError(f"MCP tool '{tool_name}' does not exist.")
        return spec.tier

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        role: MCPRole,
    ) -> Any:
        spec = self._tools.get(tool_name)
        if spec is None:
            raise NotFoundError(f"MCP tool '{tool_name}' does not exist.")

        if role == MCPRole.CS and spec.tier == ToolTier.L2:
            raise ForbiddenError(
                f"Role 'cs' is forbidden from invoking L2 tool '{tool_name}'.",
                details={"tool_name": tool_name, "tier": spec.tier.value},
            )

        raw_result = await spec.handler(arguments)
        return _serialize_result(raw_result)

    def _build_specs(self) -> list[MCPToolSpec]:
        return [
            # === L0: 7 Read-Only Public / Customer-Safe Tools ===
            MCPToolSpec(
                name="search_public_skus",
                tier=ToolTier.L0,
                description="Search active product SKUs (cost_price structurally omitted).",
                input_schema={
                    "type": "object",
                    "properties": {
                        "search": {"type": "string", "description": "SKU code, name, or category"},
                        "active_only": {"type": "boolean", "default": True},
                    },
                },
                handler=self._t_search_public_skus,
            ),
            MCPToolSpec(
                name="get_public_sku",
                tier=ToolTier.L0,
                description="Get public details for a single SKU by ID (no cost_price).",
                input_schema={
                    "type": "object",
                    "properties": {"sku_id": {"type": "string"}},
                    "required": ["sku_id"],
                },
                handler=self._t_get_public_sku,
            ),
            MCPToolSpec(
                name="check_stock_availability",
                tier=ToolTier.L0,
                description="Check real-time available, on-hand, and reserved stock for a SKU.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "warehouse_id": {"type": "string"},
                        "sku_id": {"type": "string"},
                    },
                    "required": ["warehouse_id", "sku_id"],
                },
                handler=self._t_check_stock_availability,
            ),
            MCPToolSpec(
                name="resolve_customer_identity",
                tier=ToolTier.L0,
                description=(
                    "Resolve cross-platform identity (qq/wecom/feishu/etc.) to customer profile."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "platform": {"type": "string"},
                        "external_user_id": {"type": "string"},
                    },
                    "required": ["platform", "external_user_id"],
                },
                handler=self._t_resolve_customer_identity,
            ),
            MCPToolSpec(
                name="quote_customer_price",
                tier=ToolTier.L0,
                description="Resolve customer contract/tier/list price for a SKU and quantity.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "customer_id": {"type": "string"},
                        "sku_id": {"type": "string"},
                        "quantity": {"type": "integer", "minimum": 1, "default": 1},
                    },
                    "required": ["customer_id", "sku_id"],
                },
                handler=self._t_quote_customer_price,
            ),
            MCPToolSpec(
                name="query_order_status",
                tier=ToolTier.L0,
                description=(
                    "Query order status, items, and split-package tracking/SN/packing photos."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "customer_id": {"type": "string"},
                    },
                },
                handler=self._t_query_order_status,
            ),
            MCPToolSpec(
                name="search_static_knowledge",
                tier=ToolTier.L0,
                description="Search PII-redacted static FAQ/policy/spec RAG knowledge base.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "category": {"type": "string"},
                        "top_k": {"type": "integer", "minimum": 1, "maximum": 10, "default": 3},
                    },
                    "required": ["query"],
                },
                handler=self._t_search_static_knowledge,
            ),
            # === L1: 1 Customer-Safe Reversible Action Tool ===
            MCPToolSpec(
                name="create_draft_order",
                tier=ToolTier.L1,
                description=(
                    "Create an idempotent pending_payment order and atomically reserve stock."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "customer_id": {"type": "string"},
                        "channel_platform": {"type": "string", "default": "qq"},
                        "idempotency_key": {"type": "string"},
                        "items": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "sku_id": {"type": "string"},
                                    "warehouse_id": {"type": "string"},
                                    "quantity": {"type": "integer", "minimum": 1},
                                },
                                "required": ["sku_id", "warehouse_id", "quantity"],
                            },
                            "minItems": 1,
                        },
                        "notes": {"type": "string"},
                    },
                    "required": ["customer_id", "idempotency_key", "items"],
                },
                handler=self._t_create_draft_order,
            ),
            # === L2: 3 High-Risk Internal Ops Tools ===
            MCPToolSpec(
                name="inbound_stock",
                tier=ToolTier.L2,
                description=(
                    "Add inventory to a warehouse via immutable double-entry ledger (OPS only)."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "warehouse_id": {"type": "string"},
                        "sku_id": {"type": "string"},
                        "quantity": {"type": "integer", "minimum": 1},
                        "idempotency_key": {"type": "string"},
                        "operator": {"type": "string", "default": "ops_agent"},
                        "note": {"type": "string"},
                    },
                    "required": ["warehouse_id", "sku_id", "quantity", "idempotency_key"],
                },
                handler=self._t_inbound_stock,
            ),
            MCPToolSpec(
                name="create_split_shipment",
                tier=ToolTier.L2,
                description=(
                    "Dispatch a split-package shipment with tracking, SNs, "
                    "and packing photos (OPS only)."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "carrier": {"type": "string"},
                        "tracking_number": {"type": "string"},
                        "package_no": {"type": "integer", "minimum": 1, "default": 1},
                        "packing_photo_urls": {"type": "array", "items": {"type": "string"}},
                        "items": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "order_item_id": {"type": "string"},
                                    "quantity": {"type": "integer", "minimum": 1},
                                    "serial_numbers": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                },
                                "required": ["order_item_id", "quantity"],
                            },
                            "minItems": 1,
                        },
                    },
                    "required": ["order_id", "carrier", "tracking_number", "items"],
                },
                handler=self._t_create_split_shipment,
            ),
            MCPToolSpec(
                name="reconcile_inventory",
                tier=ToolTier.L2,
                description=(
                    "Audit double-entry inventory_ledger sums against "
                    "inventory_balances (OPS only)."
                ),
                input_schema={"type": "object", "properties": {}},
                handler=self._t_reconcile_inventory,
            ),
        ]

    # --- Handlers ---
    async def _t_search_public_skus(self, args: dict[str, Any]) -> Any:
        return await self._erp.list_public_skus(
            self._tenant_id,
            search=args.get("search"),
            active_only=bool(args.get("active_only", True)),
        )

    async def _t_get_public_sku(self, args: dict[str, Any]) -> Any:
        return await self._erp.get_public_sku(self._tenant_id, str(args["sku_id"]))

    async def _t_check_stock_availability(self, args: dict[str, Any]) -> Any:
        return await self._erp.get_stock_snapshot(
            self._tenant_id,
            warehouse_id=str(args["warehouse_id"]),
            sku_id=str(args["sku_id"]),
        )

    async def _t_resolve_customer_identity(self, args: dict[str, Any]) -> Any:
        return await self._erp.resolve_customer_by_identity(
            self._tenant_id,
            platform=str(args["platform"]),
            external_user_id=str(args["external_user_id"]),
        )

    async def _t_quote_customer_price(self, args: dict[str, Any]) -> Any:
        return await self._erp.resolve_customer_price(
            self._tenant_id,
            customer_id=str(args["customer_id"]),
            sku_id=str(args["sku_id"]),
            quantity=int(args.get("quantity", 1)),
        )

    async def _t_query_order_status(self, args: dict[str, Any]) -> Any:
        order_id = args.get("order_id")
        if order_id:
            return await self._erp.get_order(self._tenant_id, str(order_id))
        customer_id = args.get("customer_id")
        return await self._erp.list_orders(
            self._tenant_id,
            customer_id=str(customer_id) if customer_id else None,
            limit=10,
        )

    async def _t_search_static_knowledge(self, args: dict[str, Any]) -> Any:
        hits = await self._rag.search(
            self._tenant_id,
            str(args["query"]),
            category=args.get("category"),
            top_k=int(args.get("top_k", 3)),
        )
        return [
            {
                "id": h.id,
                "title": h.title,
                "content": h.content,
                "category": h.category,
                "source_type": h.source_type,
                "score": h.score,
            }
            for h in hits
        ]

    async def _t_create_draft_order(self, args: dict[str, Any]) -> Any:
        req = OrderCreateRequest(
            customer_id=str(args["customer_id"]),
            channel_platform=str(args.get("channel_platform", "qq")),
            idempotency_key=str(args["idempotency_key"]),
            notes=args.get("notes"),
            items=[
                OrderItemCreateRequest(
                    sku_id=str(i["sku_id"]),
                    warehouse_id=str(i["warehouse_id"]),
                    quantity=int(i["quantity"]),
                )
                for i in args["items"]
            ],
        )
        return await self._erp.create_order(self._tenant_id, req)

    async def _t_inbound_stock(self, args: dict[str, Any]) -> Any:
        req = InventoryMovementRequest(
            warehouse_id=str(args["warehouse_id"]),
            sku_id=str(args["sku_id"]),
            quantity=int(args["quantity"]),
            idempotency_key=str(args["idempotency_key"]),
            operator=str(args.get("operator", "ops_agent")),
            note=args.get("note"),
            reference_type="mcp_inbound",
        )
        return await self._erp.inbound_stock(self._tenant_id, req)

    async def _t_create_split_shipment(self, args: dict[str, Any]) -> Any:
        req = ShipmentCreateRequest(
            carrier=str(args["carrier"]),
            tracking_number=str(args["tracking_number"]),
            package_no=int(args.get("package_no", 1)),
            packing_photo_urls=list(args.get("packing_photo_urls") or []),
            operator=str(args.get("operator", "ops_agent")),
            items=[
                ShipmentItemCreateRequest(
                    order_item_id=str(i["order_item_id"]),
                    quantity=int(i["quantity"]),
                    serial_numbers=list(i.get("serial_numbers") or []),
                )
                for i in args["items"]
            ],
        )
        return await self._erp.create_shipment(self._tenant_id, str(args["order_id"]), req)

    async def _t_reconcile_inventory(self, _args: dict[str, Any]) -> Any:
        return await self._erp.reconcile_inventory(self._tenant_id)

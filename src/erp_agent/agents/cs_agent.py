"""External omnichannel customer service agent (LangGraph StateGraph).

Security guarantees:
- Bound exclusively to `MCPRole.CS` (L0 read-only + L1 draft order tools).
- Structurally incapable of accessing SKU `cost_price` or L2 warehouse write tools.
- Enforces static/dynamic separation: live stock, prices, and orders always come
  from real-time ERP MCP tools; static policies/FAQ come from PII-redacted RAG.
"""

from __future__ import annotations

import re
from typing import Any, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.core.config import get_settings
from erp_agent.core.exceptions import NotFoundError
from erp_agent.mcp.tools import ERPMCPToolbox, MCPRole
from erp_agent.ports.erp import BaseERPConnector

_ORDER_KW = re.compile(r"(订单|发货|运单|快递|物流|单号|打包|到哪|order|ship|track)", re.IGNORECASE)
_STOCK_PRICE_KW = re.compile(
    r"(库存|现货|有货|多少钱|报价|单价|价格|几台|多少台|sku|price|stock|quote|买)",
    re.IGNORECASE,
)


class CSAgentState(TypedDict, total=False):
    tenant_id: str
    platform: str
    external_user_id: str
    user_text: str
    customer_profile: dict[str, Any] | None
    static_hits: list[dict[str, Any]]
    sku_matches: list[dict[str, Any]]
    stock_snapshots: list[dict[str, Any]]
    price_quotes: list[dict[str, Any]]
    orders: list[dict[str, Any]]
    tools_called: list[str]
    reply_text: str


class CSAgent:
    """LangGraph-powered omnichannel CS agent using only L0/L1 MCP tools."""

    def __init__(
        self,
        *,
        tenant_id: str,
        erp: BaseERPConnector,
        session: AsyncSession,
        llm: Any | None = None,
    ) -> None:
        self._tenant_id = tenant_id
        self._erp = erp
        self._toolbox = ERPMCPToolbox(tenant_id=tenant_id, erp=erp, session=session)
        self._llm = llm
        self._graph = self._build_graph()

    def _get_llm(self) -> Any | None:
        if self._llm is not None:
            return self._llm
        settings = get_settings()
        if not settings.llm_api_key:
            return None
        return ChatOpenAI(
            model=settings.llm_model,
            api_key=SecretStr(settings.llm_api_key),
            base_url=settings.llm_base_url,
            temperature=settings.llm_temperature,
        )

    def _build_graph(self) -> Any:
        builder = StateGraph(CSAgentState)
        builder.add_node("resolve_identity", self._node_resolve_identity)
        builder.add_node("retrieve_static_knowledge", self._node_retrieve_static_knowledge)
        builder.add_node("query_live_erp", self._node_query_live_erp)
        builder.add_node("compose_reply", self._node_compose_reply)

        builder.add_edge(START, "resolve_identity")
        builder.add_edge("resolve_identity", "retrieve_static_knowledge")
        builder.add_edge("retrieve_static_knowledge", "query_live_erp")
        builder.add_edge("query_live_erp", "compose_reply")
        builder.add_edge("compose_reply", END)
        return builder.compile()

    async def run(
        self,
        *,
        platform: str,
        external_user_id: str,
        user_text: str,
    ) -> CSAgentState:
        initial: CSAgentState = {
            "tenant_id": self._tenant_id,
            "platform": platform,
            "external_user_id": external_user_id,
            "user_text": user_text,
            "tools_called": [],
        }
        result: CSAgentState = await self._graph.ainvoke(initial)
        return result

    async def _node_resolve_identity(self, state: CSAgentState) -> dict[str, Any]:
        tools_called = list(state.get("tools_called") or [])
        try:
            profile = await self._toolbox.call_tool(
                "resolve_customer_identity",
                {
                    "platform": state["platform"],
                    "external_user_id": state["external_user_id"],
                },
                role=MCPRole.CS,
            )
            tools_called.append("resolve_customer_identity")
            return {"customer_profile": profile, "tools_called": tools_called}
        except NotFoundError:
            tools_called.append("resolve_customer_identity")
            return {"customer_profile": None, "tools_called": tools_called}

    async def _node_retrieve_static_knowledge(self, state: CSAgentState) -> dict[str, Any]:
        tools_called = list(state.get("tools_called") or [])
        hits = await self._toolbox.call_tool(
            "search_static_knowledge",
            {"query": state["user_text"], "top_k": 3},
            role=MCPRole.CS,
        )
        tools_called.append("search_static_knowledge")
        return {"static_hits": hits, "tools_called": tools_called}

    async def _node_query_live_erp(self, state: CSAgentState) -> dict[str, Any]:
        text = state["user_text"]
        customer = state.get("customer_profile")
        tools_called = list(state.get("tools_called") or [])

        sku_matches: list[dict[str, Any]] = []
        stock_snapshots: list[dict[str, Any]] = []
        price_quotes: list[dict[str, Any]] = []
        orders: list[dict[str, Any]] = []

        if _STOCK_PRICE_KW.search(text):
            all_skus = await self._toolbox.call_tool(
                "search_public_skus", {"active_only": True}, role=MCPRole.CS
            )
            tools_called.append("search_public_skus")

            lowered = text.lower()
            matched = [
                s
                for s in all_skus
                if s["sku_code"].lower() in lowered or s["name"].lower() in lowered
            ]
            sku_matches = matched or all_skus[:3]

            warehouses = await self._erp.list_warehouses(self._tenant_id)
            default_wh = warehouses[0] if warehouses else None

            for sku in sku_matches[:3]:
                if default_wh is not None:
                    try:
                        snap = await self._toolbox.call_tool(
                            "check_stock_availability",
                            {"warehouse_id": default_wh.id, "sku_id": sku["id"]},
                            role=MCPRole.CS,
                        )
                        tools_called.append("check_stock_availability")
                        snap["sku_code"] = sku["sku_code"]
                        snap["sku_name"] = sku["name"]
                        snap["warehouse_name"] = default_wh.name
                        stock_snapshots.append(snap)
                    except NotFoundError:
                        pass

                if customer is not None:
                    quote = await self._toolbox.call_tool(
                        "quote_customer_price",
                        {
                            "customer_id": customer["id"],
                            "sku_id": sku["id"],
                            "quantity": 1,
                        },
                        role=MCPRole.CS,
                    )
                    tools_called.append("quote_customer_price")
                    quote["sku_name"] = sku["name"]
                    price_quotes.append(quote)

        if _ORDER_KW.search(text) and customer is not None:
            orders = await self._toolbox.call_tool(
                "query_order_status",
                {"customer_id": customer["id"]},
                role=MCPRole.CS,
            )
            tools_called.append("query_order_status")

        return {
            "sku_matches": sku_matches,
            "stock_snapshots": stock_snapshots,
            "price_quotes": price_quotes,
            "orders": orders,
            "tools_called": tools_called,
        }

    async def _node_compose_reply(self, state: CSAgentState) -> dict[str, Any]:
        llm = self._get_llm()
        if llm is not None:
            system_prompt = (
                "你是专业、克制的商业智能客服（CSAgent）。"
                "严禁编造库存、价格或运单号，必须严格依据实时 ERP 工具数据与静态知识库作答。"
                "绝对禁止提及或猜测任何采购成本价/进货价。"
            )
            context = {
                "customer": state.get("customer_profile"),
                "stock": state.get("stock_snapshots", []),
                "quotes": state.get("price_quotes", []),
                "orders": state.get("orders", []),
                "static_faq": state.get("static_hits", []),
            }
            resp = await llm.ainvoke(
                [
                    SystemMessage(content=system_prompt),
                    HumanMessage(
                        content=f"客户消息：{state['user_text']}\n\n实时工具与知识库上下文：{context}"
                    ),
                ]
            )
            return {"reply_text": str(resp.content).strip()}

        # Grounded deterministic composer (zero external API dependency for offline/tests)
        parts: list[str] = []
        customer = state.get("customer_profile")
        greeting = f"{customer['name']}您好，" if customer else "您好，"

        stock_snaps = state.get("stock_snapshots") or []
        quotes = state.get("price_quotes") or []
        orders = state.get("orders") or []
        static_hits = state.get("static_hits") or []

        if stock_snaps:
            lines = [
                f"- {s['sku_name']} ({s['sku_code']})："
                f"{s['warehouse_name']} 当前可用现货 {s['available_qty']} 件"
                for s in stock_snaps
            ]
            parts.append("实时库存如下：\n" + "\n".join(lines))

        if quotes:
            lines = []
            for q in quotes:
                label = "专属协议价" if q["price_source"] == "agreement" else "客户报价"
                lines.append(
                    f"- {q['sku_name']} ({q['sku_code']})："
                    f"{label} {q['unit_price']} {q['currency']}"
                )
            parts.append("为您核对的专属报价：\n" + "\n".join(lines))
        elif state.get("sku_matches") and not quotes:
            lines = [
                f"- {s['name']} ({s['sku_code']})：牌价 {s['list_price']} {s['currency']}"
                for s in state["sku_matches"][:3]
            ]
            parts.append("商品参考价格：\n" + "\n".join(lines))

        if orders:
            latest = orders[0]
            ship_lines: list[str] = []
            for shp in latest.get("shipments") or []:
                photos = (
                    f"，打包照 {len(shp['packing_photo_urls'])} 张"
                    if shp.get("packing_photo_urls")
                    else ""
                )
                ship_lines.append(
                    f"  包裹#{shp['package_no']}：{shp['carrier']} {shp['tracking_number']}{photos}"
                )
            ship_text = ("\n" + "\n".join(ship_lines)) if ship_lines else "（暂未发货）"
            parts.append(
                f"您最近的订单 {latest['order_no']} 当前状态为 [{latest['status']}]，"
                f"金额 {latest['total_amount']} {latest['currency']}。{ship_text}"
            )

        if static_hits and (not parts or static_hits[0]["score"] >= 0.35):
            parts.append(f"相关说明：{static_hits[0]['content']}")

        if not parts:
            parts.append(
                "已收到您的咨询，请告诉我您想了解的商品型号、数量或订单号，我立刻为您核实。"
            )

        return {"reply_text": greeting + "\n".join(parts)}

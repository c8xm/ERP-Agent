"""Internal operations agent (LangGraph StateGraph with native interrupt() approval gate).

All mutating L2 MCP tools (`inbound_stock`, `create_split_shipment`) pause at
LangGraph `interrupt()`, persisting a durable `OpsApprovalRequest` row until a
human operator explicitly approves or rejects via `resume_approval()`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.core.exceptions import NotFoundError, ValidationError
from erp_agent.db.models import OpsApprovalRequest
from erp_agent.mcp.tools import ERPMCPToolbox, MCPRole, ToolTier
from erp_agent.ports.erp import BaseERPConnector

_APPROVAL_REQUIRED_TOOLS = frozenset({"inbound_stock", "create_split_shipment"})


class OpsAgentState(TypedDict, total=False):
    tenant_id: str
    thread_id: str
    tool_name: str
    arguments: dict[str, Any]
    requested_by: str
    summary: str
    approved: bool
    decided_by: str | None
    decision_note: str | None
    status: str
    result: Any


@dataclass(frozen=True)
class OpsExecutionResponse:
    thread_id: str
    status: str  # "pending_approval" | "executed" | "rejected"
    tool_name: str
    summary: str
    interrupt_payload: dict[str, Any] | None = None
    result: Any = None


class OpsAgentService:
    """LangGraph OpsAgent orchestrating L2 tools behind native interrupt() human approval."""

    def __init__(self, *, checkpointer: MemorySaver | None = None) -> None:
        self._checkpointer = checkpointer or MemorySaver()

    def _compile_graph(self, toolbox: ERPMCPToolbox) -> Any:
        async def _validate_node(state: OpsAgentState) -> dict[str, Any]:
            tool_name = state["tool_name"]
            tier = toolbox.get_tool_tier(tool_name)
            summary = (
                f"[{tier.value}] Request to execute `{tool_name}` with args={state['arguments']}"
            )
            return {"summary": summary}

        async def _approval_gate_node(state: OpsAgentState) -> dict[str, Any]:
            tool_name = state["tool_name"]
            if tool_name not in _APPROVAL_REQUIRED_TOOLS:
                return {
                    "approved": True,
                    "decided_by": "auto_policy",
                    "decision_note": "Read-only L2 audit tool auto-approved",
                }

            decision: dict[str, Any] = interrupt(
                {
                    "type": "ops_human_approval_required",
                    "thread_id": state["thread_id"],
                    "tenant_id": state["tenant_id"],
                    "tool_name": tool_name,
                    "arguments": state["arguments"],
                    "summary": state["summary"],
                }
            )
            return {
                "approved": bool(decision.get("approved", False)),
                "decided_by": decision.get("decided_by"),
                "decision_note": decision.get("note"),
            }

        async def _execute_node(state: OpsAgentState) -> dict[str, Any]:
            if not state.get("approved", False):
                return {"status": "rejected", "result": None}

            res = await toolbox.call_tool(
                state["tool_name"],
                state["arguments"],
                role=MCPRole.OPS,
            )
            return {"status": "executed", "result": res}

        builder = StateGraph(OpsAgentState)
        builder.add_node("validate", _validate_node)
        builder.add_node("approval_gate", _approval_gate_node)
        builder.add_node("execute", _execute_node)

        builder.add_edge(START, "validate")
        builder.add_edge("validate", "approval_gate")
        builder.add_edge("approval_gate", "execute")
        builder.add_edge("execute", END)
        return builder.compile(checkpointer=self._checkpointer)

    async def submit_action(
        self,
        *,
        tenant_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        erp: BaseERPConnector,
        session: AsyncSession,
        requested_by: str = "ops_agent",
        thread_id: str | None = None,
    ) -> OpsExecutionResponse:
        toolbox = ERPMCPToolbox(tenant_id=tenant_id, erp=erp, session=session)
        # Validate tool exists and is allowed for ops
        tier = toolbox.get_tool_tier(tool_name)
        if tier not in {ToolTier.L0, ToolTier.L1, ToolTier.L2}:
            raise ValidationError(f"Unsupported tool tier for '{tool_name}'.")

        tid = thread_id or f"ops-{uuid4().hex[:12]}"
        graph = self._compile_graph(toolbox)
        config = {"configurable": {"thread_id": tid}}

        output = await graph.ainvoke(
            {
                "tenant_id": tenant_id,
                "thread_id": tid,
                "tool_name": tool_name,
                "arguments": arguments,
                "requested_by": requested_by,
            },
            config=config,
        )

        # Detect LangGraph native interrupt
        interrupts = output.get("__interrupt__")
        if interrupts:
            intr_val = (
                interrupts[0].value if hasattr(interrupts[0], "value") else dict(interrupts[0])
            )
            approval = OpsApprovalRequest(
                tenant_id=tenant_id,
                thread_id=tid,
                action_type=tool_name,
                tool_name=tool_name,
                payload_json=arguments,
                summary=str(intr_val.get("summary", "")),
                status="pending",
                requested_by=requested_by,
            )
            session.add(approval)
            await session.commit()
            return OpsExecutionResponse(
                thread_id=tid,
                status="pending_approval",
                tool_name=tool_name,
                summary=approval.summary,
                interrupt_payload=intr_val,
            )

        # Auto-approved (e.g., read-only reconcile_inventory)
        approval = OpsApprovalRequest(
            tenant_id=tenant_id,
            thread_id=tid,
            action_type=tool_name,
            tool_name=tool_name,
            payload_json=arguments,
            summary=str(output.get("summary", "")),
            status=str(output.get("status", "executed")),
            requested_by=requested_by,
            decided_by=output.get("decided_by"),
            decision_note=output.get("decision_note"),
            result_json=output.get("result"),
        )
        session.add(approval)
        await session.commit()
        return OpsExecutionResponse(
            thread_id=tid,
            status=approval.status,
            tool_name=tool_name,
            summary=approval.summary,
            result=output.get("result"),
        )

    async def resume_approval(
        self,
        *,
        tenant_id: str,
        thread_id: str,
        approved: bool,
        decided_by: str,
        erp: BaseERPConnector,
        session: AsyncSession,
        note: str | None = None,
    ) -> OpsExecutionResponse:
        record = await session.scalar(
            select(OpsApprovalRequest).where(
                OpsApprovalRequest.tenant_id == tenant_id,
                OpsApprovalRequest.thread_id == thread_id,
            )
        )
        if record is None:
            raise NotFoundError(f"Ops approval thread '{thread_id}' not found.")
        if record.status != "pending":
            raise ValidationError(
                f"Ops approval thread '{thread_id}' is already finalized "
                f"with status '{record.status}'."
            )

        toolbox = ERPMCPToolbox(tenant_id=tenant_id, erp=erp, session=session)
        graph = self._compile_graph(toolbox)
        config = {"configurable": {"thread_id": thread_id}}

        output = await graph.ainvoke(
            Command(
                resume={
                    "approved": approved,
                    "decided_by": decided_by,
                    "note": note,
                }
            ),
            config=config,
        )

        record.status = str(output.get("status", "rejected"))
        record.decided_by = decided_by
        record.decision_note = note
        record.result_json = output.get("result")
        await session.commit()

        return OpsExecutionResponse(
            thread_id=thread_id,
            status=record.status,
            tool_name=record.tool_name,
            summary=record.summary,
            result=output.get("result"),
        )


# Process-level singleton preserving in-memory LangGraph checkpoints across API requests
ops_agent_service = OpsAgentService()

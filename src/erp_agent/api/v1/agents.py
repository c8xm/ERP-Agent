"""LangGraph CSAgent & OpsAgent (with human interrupt approval) API endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.agents.cs_agent import CSAgent
from erp_agent.agents.ops_agent import ops_agent_service
from erp_agent.api.deps import get_erp_connector, get_tenant_id, require_internal_auth
from erp_agent.db.models import OpsApprovalRequest
from erp_agent.db.session import get_db_session
from erp_agent.ports.erp import BaseERPConnector

router = APIRouter(prefix="/agents", tags=["agents"])


class CSChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: str = Field(default="qq", min_length=1, max_length=32)
    external_user_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1)


class CSChatResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reply_text: str
    customer_id: str | None = None
    tools_called: list[str] = Field(default_factory=list)


class OpsActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    requested_by: str = Field(default="ops_user", min_length=1, max_length=64)
    thread_id: str | None = Field(default=None, max_length=64)


class OpsApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool
    decided_by: str = Field(min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=500)


class OpsActionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: str
    status: str
    tool_name: str
    summary: str
    interrupt_payload: dict[str, Any] | None = None
    result: Any = None


@router.post("/cs/chat", response_model=CSChatResponse)
async def cs_agent_chat(
    req: CSChatRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
    session: AsyncSession = Depends(get_db_session),
) -> CSChatResponse:
    agent = CSAgent(tenant_id=tenant_id, erp=erp, session=session)
    state = await agent.run(
        platform=req.platform,
        external_user_id=req.external_user_id,
        user_text=req.text,
    )
    customer = state.get("customer_profile")
    return CSChatResponse(
        reply_text=str(state.get("reply_text", "")),
        customer_id=customer["id"] if customer else None,
        tools_called=list(state.get("tools_called") or []),
    )


@router.post(
    "/ops/actions",
    response_model=OpsActionResponse,
    dependencies=[Depends(require_internal_auth)],
)
async def submit_ops_action(
    req: OpsActionRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
    session: AsyncSession = Depends(get_db_session),
) -> OpsActionResponse:
    res = await ops_agent_service.submit_action(
        tenant_id=tenant_id,
        tool_name=req.tool_name,
        arguments=req.arguments,
        erp=erp,
        session=session,
        requested_by=req.requested_by,
        thread_id=req.thread_id,
    )
    return OpsActionResponse(
        thread_id=res.thread_id,
        status=res.status,
        tool_name=res.tool_name,
        summary=res.summary,
        interrupt_payload=res.interrupt_payload,
        result=res.result,
    )


@router.post(
    "/ops/approvals/{thread_id}/resume",
    response_model=OpsActionResponse,
    dependencies=[Depends(require_internal_auth)],
)
async def resume_ops_approval(
    thread_id: str,
    req: OpsApprovalDecisionRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
    session: AsyncSession = Depends(get_db_session),
) -> OpsActionResponse:
    res = await ops_agent_service.resume_approval(
        tenant_id=tenant_id,
        thread_id=thread_id,
        approved=req.approved,
        decided_by=req.decided_by,
        erp=erp,
        session=session,
        note=req.note,
    )
    return OpsActionResponse(
        thread_id=res.thread_id,
        status=res.status,
        tool_name=res.tool_name,
        summary=res.summary,
        result=res.result,
    )


@router.get(
    "/ops/approvals",
    dependencies=[Depends(require_internal_auth)],
)
async def list_ops_approvals(
    status_filter: str | None = Query(default=None, alias="status"),
    tenant_id: str = Depends(get_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    stmt = select(OpsApprovalRequest).where(OpsApprovalRequest.tenant_id == tenant_id)
    if status_filter:
        stmt = stmt.where(OpsApprovalRequest.status == status_filter)
    stmt = stmt.order_by(OpsApprovalRequest.created_at.desc()).limit(50)
    rows = (await session.scalars(stmt)).all()
    return [
        {
            "id": r.id,
            "thread_id": r.thread_id,
            "tool_name": r.tool_name,
            "summary": r.summary,
            "status": r.status,
            "requested_by": r.requested_by,
            "decided_by": r.decided_by,
            "decision_note": r.decision_note,
            "result_json": r.result_json,
        }
        for r in rows
    ]

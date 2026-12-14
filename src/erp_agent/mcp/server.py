"""Streamable HTTP MCP endpoint (/mcp) implementing MCP JSON-RPC 2.0 transport."""

from __future__ import annotations

import hmac
import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent import __version__
from erp_agent.api.deps import get_erp_connector, get_tenant_id
from erp_agent.core.config import Settings, get_settings
from erp_agent.core.exceptions import ERPAgentError, UnauthorizedError
from erp_agent.db.session import get_db_session
from erp_agent.mcp.tools import ERPMCPToolbox, MCPRole
from erp_agent.ports.erp import BaseERPConnector

router = APIRouter(tags=["mcp"])

MCP_PROTOCOL_VERSION = "2025-03-26"


def _jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_err(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _resolve_mcp_role(
    raw_role: str | None,
    internal_key: str | None,
    settings: Settings,
) -> MCPRole:
    role_str = (raw_role or "cs").strip().lower()
    if role_str == "ops":
        if not internal_key or not hmac.compare_digest(internal_key, settings.internal_api_key):
            raise UnauthorizedError(
                "X-Internal-API-Key is required when requesting MCP role 'ops'."
            )
        return MCPRole.OPS
    return MCPRole.CS


@router.post("/mcp")
async def mcp_streamable_http(
    request: Request,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    x_mcp_role: Annotated[str | None, Header(alias="X-MCP-Role")] = None,
    x_internal_api_key: Annotated[str | None, Header(alias="X-Internal-API-Key")] = None,
) -> Response:
    """MCP Streamable HTTP transport supporting JSON & SSE responses."""
    role = _resolve_mcp_role(x_mcp_role, x_internal_api_key, settings)
    payload: dict[str, Any] = await request.json()
    method = str(payload.get("method", ""))
    req_id = payload.get("id")
    params = payload.get("params") or {}

    if method == "notifications/initialized":
        return Response(status_code=202)

    toolbox = ERPMCPToolbox(tenant_id=tenant_id, erp=erp, session=session)

    if method == "initialize":
        body = _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "erp-agent-mcp",
                    "version": __version__,
                    "tenant_id": tenant_id,
                    "role": role.value,
                },
            },
        )
    elif method == "ping":
        body = _jsonrpc_ok(req_id, {})
    elif method == "tools/list":
        body = _jsonrpc_ok(req_id, {"tools": toolbox.list_tools(role=role)})
    elif method == "tools/call":
        tool_name = str(params.get("name", ""))
        arguments = dict(params.get("arguments") or {})
        try:
            data = await toolbox.call_tool(tool_name, arguments, role=role)
            body = _jsonrpc_ok(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(data, ensure_ascii=False),
                        }
                    ],
                    "structuredContent": data,
                    "isError": False,
                },
            )
        except ERPAgentError as exc:
            body = _jsonrpc_ok(
                req_id,
                {
                    "content": [{"type": "text", "text": exc.message}],
                    "structuredContent": {
                        "error_code": exc.error_code,
                        "message": exc.message,
                        "details": exc.details,
                    },
                    "isError": True,
                },
            )
    else:
        body = _jsonrpc_err(req_id, -32601, f"Method '{method}' not found")

    accept = request.headers.get("accept", "")
    if "text/event-stream" in accept and "application/json" not in accept:

        async def _sse_stream():
            yield f"event: message\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            _sse_stream(),
            media_type="text/event-stream",
            headers={"MCP-Protocol-Version": MCP_PROTOCOL_VERSION},
        )

    return JSONResponse(
        content=body,
        headers={"MCP-Protocol-Version": MCP_PROTOCOL_VERSION},
    )

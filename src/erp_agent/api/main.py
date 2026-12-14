"""FastAPI application factory and hexagonal adapter bootstrap."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from erp_agent import __version__
from erp_agent.adapters.channels.langbot_proxy import LangBotProxyAdapter
from erp_agent.adapters.erp.builtin.connector import register_builtin_erp
from erp_agent.api.v1.router import v1_router
from erp_agent.core.exceptions import ERPAgentError
from erp_agent.mcp.server import router as mcp_router
from erp_agent.ports.registry import channel_registry


def register_default_adapters() -> None:
    """Register built-in ERP connector and dumb channel proxies."""
    register_builtin_erp()
    if not channel_registry.has("langbot_proxy"):
        channel_registry.register(
            "langbot_proxy",
            lambda **kwargs: LangBotProxyAdapter(**kwargs),
        )


def create_app() -> FastAPI:
    register_default_adapters()

    app = FastAPI(
        title="ERP-Agent v3 Commerce Hub",
        version=__version__,
        description="Omnichannel + Multi-ERP Pluggable AI Commerce Hub (Hexagonal, Multi-Tenant)",
    )

    @app.exception_handler(ERPAgentError)
    async def _domain_error_handler(_request: Request, exc: ERPAgentError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error_code": exc.error_code,
                "message": exc.message,
                "details": exc.details,
            },
        )

    app.include_router(v1_router)
    app.include_router(mcp_router)
    return app


app = create_app()

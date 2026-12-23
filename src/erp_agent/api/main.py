"""FastAPI application factory and hexagonal adapter bootstrap."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from erp_agent import __version__
from erp_agent.adapters.channels.langbot_proxy import LangBotProxyAdapter
from erp_agent.adapters.channels.onebot_v11 import OneBotV11Adapter
from erp_agent.adapters.channels.wecom import WeComChannelAdapter
from erp_agent.adapters.erp.builtin.connector import register_builtin_erp
from erp_agent.adapters.erp.odoo import register_odoo_erp
from erp_agent.api.v1.router import v1_router
from erp_agent.core.config import get_settings
from erp_agent.core.exceptions import ERPAgentError
from erp_agent.db.base import Base
from erp_agent.db.session import get_engine
from erp_agent.mcp.server import router as mcp_router
from erp_agent.ports.registry import channel_registry


def register_default_adapters() -> None:
    """Register built-in & external ERP connectors and omnichannel proxies."""
    register_builtin_erp()
    register_odoo_erp()
    if not channel_registry.has("langbot_proxy"):
        channel_registry.register(
            "langbot_proxy",
            lambda **kwargs: LangBotProxyAdapter(**kwargs),
        )
    if not channel_registry.has("wecom"):
        channel_registry.register(
            "wecom",
            lambda **kwargs: WeComChannelAdapter(**kwargs),
        )
    if not channel_registry.has("onebot_v11"):
        channel_registry.register(
            "onebot_v11",
            lambda **kwargs: OneBotV11Adapter(**kwargs),
        )


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    if settings.auto_init_sqlite and settings.database_url.startswith("sqlite"):
        # Ensure parent directory exists for file-backed SQLite Lite mode
        if ":///" in settings.database_url:
            db_path = settings.database_url.split(":///", 1)[1]
            if db_path and db_path != ":memory:":
                Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        engine = get_engine()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    worker = None
    if settings.qq_official_enabled:
        from erp_agent.adapters.channels.qq_official import run_gateway

        if not settings.qq_app_id or not settings.qq_app_secret or not settings.qq_internal_ids:
            raise RuntimeError("Configure official QQ credentials and excluded OpenIDs")
        worker = asyncio.create_task(run_gateway(settings))
    learner = None
    if settings.learning_enabled and settings.learning_interval_seconds:
        from erp_agent.learning.worker import run_worker

        learner = asyncio.create_task(run_worker(settings))
    try:
        yield
    finally:
        if learner:
            learner.cancel()
            with suppress(asyncio.CancelledError):
                await learner
        if worker:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


def create_app() -> FastAPI:
    register_default_adapters()

    app = FastAPI(
        title="ERP-Agent v3 Commerce Hub",
        version=__version__,
        description="Omnichannel + Multi-ERP Pluggable AI Commerce Hub (Hexagonal, Multi-Tenant)",
        lifespan=_lifespan,
    )

    settings = get_settings()
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins or ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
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

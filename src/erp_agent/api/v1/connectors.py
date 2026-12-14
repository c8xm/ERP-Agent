"""Pluggable connector introspection and LangBot dumb proxy webhook endpoint."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from erp_agent.core.config import Settings, get_settings
from erp_agent.core.exceptions import UnauthorizedError
from erp_agent.ports.channel import ChannelMessage
from erp_agent.ports.erp import ERPProviderInfo
from erp_agent.ports.registry import channel_registry, erp_registry

router = APIRouter(tags=["connectors"])


@router.get("/connectors/erp", response_model=list[ERPProviderInfo])
async def list_erp_providers() -> list[ERPProviderInfo]:
    return erp_registry.list_providers()


@router.get("/connectors/channels", response_model=list[str])
async def list_channel_adapters() -> list[str]:
    return channel_registry.list_adapters()


@router.post("/channels/langbot/webhook", response_model=ChannelMessage)
async def langbot_inbound_webhook(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> ChannelMessage:
    raw_body = await request.body()
    adapter = channel_registry.create(
        "langbot_proxy",
        webhook_secret=settings.langbot_webhook_secret,
    )
    if not adapter.verify_webhook(dict(request.headers), raw_body):
        raise UnauthorizedError("Invalid LangBot webhook secret.")
    payload: dict[str, Any] = await request.json()
    return await adapter.parse_inbound(payload, default_tenant_id=settings.default_tenant_id)

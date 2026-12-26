"""Pluggable connector introspection, LangBot dumb proxy webhook, and QQ auto-reply loop."""

from __future__ import annotations

from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.adapters.channels.onebot_v11 import OneBotV11Adapter
from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.channels.approved_reply import plan
from erp_agent.channels.delivery_policy import persist_silence
from erp_agent.channels.guards import HumanTakeoverGuard
from erp_agent.channels.ingestion import ids, ingest
from erp_agent.channels.orchestrator import ChannelOrchestrator
from erp_agent.core.config import Settings, get_settings
from erp_agent.core.exceptions import UnauthorizedError
from erp_agent.db.session import get_db_session, get_session_factory
from erp_agent.ports.channel import ChannelMessage
from erp_agent.ports.erp import ERPProviderInfo
from erp_agent.ports.registry import channel_registry, erp_registry

router = APIRouter(tags=["connectors"])

# Shared process-level silence guard & OneBot self-echo tracker
shared_silence_guard = HumanTakeoverGuard(
    default_ttl_seconds=get_settings().human_takeover_silence_seconds
)
shared_onebot_ai_msg_ids: deque[str] = deque(maxlen=500)
_shared_onebot_orchestrator: ChannelOrchestrator | None = None


def _get_onebot_orchestrator(adapter: OneBotV11Adapter, settings: Settings) -> ChannelOrchestrator:
    global _shared_onebot_orchestrator
    if _shared_onebot_orchestrator is None:
        _shared_onebot_orchestrator = ChannelOrchestrator(
            faq_policy=plan,
            allow_faq_delivery=True,
            silence_guard=shared_silence_guard,
            debounce_seconds=settings.channel_debounce_seconds,
            erp_factory=lambda s: BuiltInERPConnector(session=s),
            session_factory=get_session_factory(),
            adapter_resolver=lambda _name: adapter,
        )
    return _shared_onebot_orchestrator


class SilenceToggleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: str = Field(default="qq", min_length=1, max_length=32)
    conversation_id: str = Field(min_length=1, max_length=128)
    ttl_seconds: int | None = Field(default=None, ge=1, le=86400)


class AutoReplyEventResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    reply_text: str | None = None
    silence_remaining_seconds: int = 0
    buffered_count: int = 0
    turn_id: str | None = None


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
        outbound_url=settings.langbot_outbound_url,
    )
    if not adapter.verify_webhook(dict(request.headers), raw_body):
        raise UnauthorizedError("Invalid LangBot webhook secret.")
    payload: dict[str, Any] = await request.json()
    return await adapter.parse_inbound(payload, default_tenant_id=settings.default_tenant_id)


@router.post("/channels/langbot/events", response_model=AutoReplyEventResponse)
async def langbot_auto_reply_event(
    request: Request,
    immediate: bool = Query(default=False),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AutoReplyEventResponse:
    """Production QQ/omnichannel auto-reply webhook with 2.5s debounce & 30m silence guard."""
    raw_body = await request.body()
    adapter = channel_registry.create(
        "langbot_proxy",
        webhook_secret=settings.langbot_webhook_secret,
        outbound_url=settings.langbot_outbound_url,
    )
    if not adapter.verify_webhook(dict(request.headers), raw_body):
        raise UnauthorizedError("Invalid LangBot webhook secret.")

    payload: dict[str, Any] = await request.json()
    msg = await adapter.parse_inbound(payload, default_tenant_id=settings.default_tenant_id)
    if msg.platform.value == "qq":
        if msg.external_user_id in ids(settings.qq_internal_ids) | ids(settings.qq_system_ids):
            return AutoReplyEventResponse(status="excluded")
        if msg.is_group and not msg.is_from_human_agent and payload.get("is_at_bot") is not True:
            return AutoReplyEventResponse(status="ignored_group_without_at")

    @asynccontextmanager
    async def _borrowed_session() -> AsyncIterator[AsyncSession]:
        yield session

    orchestrator = ChannelOrchestrator(
        silence_guard=shared_silence_guard,
        debounce_seconds=settings.channel_debounce_seconds,
        erp_factory=lambda s: BuiltInERPConnector(session=s),
        session_factory=_borrowed_session,
        adapter_resolver=lambda _name: adapter,
    )
    result = await orchestrator.handle_inbound(msg, immediate=immediate)
    return AutoReplyEventResponse(
        status=result.status,
        reply_text=result.reply_text,
        silence_remaining_seconds=result.silence_remaining_seconds,
        buffered_count=result.buffered_count,
        turn_id=result.turn_id,
    )


@router.post("/channels/wecom/events", response_model=AutoReplyEventResponse)
async def wecom_auto_reply_event(
    request: Request,
    immediate: bool = Query(default=False),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AutoReplyEventResponse:
    """WeCom (企业微信) auto-reply webhook sharing the exact same debounce & silence pipeline."""
    raw_body = await request.body()
    adapter = channel_registry.create(
        "wecom",
        callback_token=settings.wecom_token,
        access_token=settings.wecom_access_token,
    )
    if not adapter.verify_webhook(dict(request.headers), raw_body):
        raise UnauthorizedError("Invalid WeCom callback signature.")

    payload: dict[str, Any] = await request.json()
    msg = await adapter.parse_inbound(payload, default_tenant_id=settings.default_tenant_id)

    @asynccontextmanager
    async def _borrowed_session() -> AsyncIterator[AsyncSession]:
        yield session

    orchestrator = ChannelOrchestrator(
        silence_guard=shared_silence_guard,
        debounce_seconds=settings.channel_debounce_seconds,
        erp_factory=lambda s: BuiltInERPConnector(session=s),
        session_factory=_borrowed_session,
        adapter_resolver=lambda _name: adapter,
    )
    result = await orchestrator.handle_inbound(msg, immediate=immediate)
    return AutoReplyEventResponse(
        status=result.status,
        reply_text=result.reply_text,
        silence_remaining_seconds=result.silence_remaining_seconds,
        buffered_count=result.buffered_count,
        turn_id=result.turn_id,
    )


@router.post("/channels/onebot/events", response_model=AutoReplyEventResponse)
async def onebot_v11_auto_reply_event(
    request: Request,
    immediate: bool = Query(default=False),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AutoReplyEventResponse:
    """Direct NapCatQQ OneBot v11 HTTP POST webhook (zero-Docker, zero-LangBot).

    - Ignores heartbeats, notices, AI self-echoes.
    - Activates 30-minute silence automatically when a real human replies in QQ.
    - Buffers bursts over 2.5s debounce window before replying via NapCatQQ HTTP API.
    """
    raw_body = await request.body()
    adapter = OneBotV11Adapter(
        api_url=settings.onebot_api_url,
        expected_account=settings.qq_auto_account,
        access_token=settings.onebot_access_token,
        webhook_secret=settings.onebot_webhook_secret,
        group_require_at=settings.onebot_group_require_at,
        recent_ai_message_ids=shared_onebot_ai_msg_ids,
    )
    if not adapter.verify_webhook(dict(request.headers), raw_body):
        raise UnauthorizedError("Invalid OneBot v11 X-Signature.")

    if settings.auto_reply_enabled and settings.qq_reply_mode == "auto":
        immediate = False

    payload: dict[str, Any] = await request.json()
    ignore, reason = adapter.should_ignore_event(payload)
    if ignore:
        return AutoReplyEventResponse(status=reason)

    msg = await adapter.parse_inbound(payload, default_tenant_id=settings.default_tenant_id)

    reason = await ingest(session, msg, settings)
    if reason:
        return AutoReplyEventResponse(status=reason)

    if immediate:

        @asynccontextmanager
        async def _borrowed_session() -> AsyncIterator[AsyncSession]:
            yield session

        orchestrator = ChannelOrchestrator(
            silence_guard=shared_silence_guard,
            debounce_seconds=settings.channel_debounce_seconds,
            erp_factory=lambda s: BuiltInERPConnector(session=s),
            session_factory=_borrowed_session,
            adapter_resolver=lambda _name: adapter,
        )
    else:
        orchestrator = _get_onebot_orchestrator(adapter, settings)

    result = await orchestrator.handle_inbound(msg, immediate=immediate)
    return AutoReplyEventResponse(
        status=result.status,
        reply_text=result.reply_text,
        silence_remaining_seconds=result.silence_remaining_seconds,
        buffered_count=result.buffered_count,
        turn_id=result.turn_id,
    )


@router.post(
    "/channels/silence/activate",
    dependencies=[Depends(require_internal_auth)],
)
async def activate_silence(
    req: SilenceToggleRequest,
    db: AsyncSession = Depends(get_db_session),
    tenant_id: str = Depends(get_tenant_id),
) -> dict[str, Any]:
    ttl = await shared_silence_guard.activate_silence(
        tenant_id, req.platform, req.conversation_id, ttl_seconds=req.ttl_seconds
    )
    await persist_silence(db, tenant_id, req.platform, req.conversation_id, ttl)
    return {"status": "silenced", "ttl_seconds": ttl}


@router.post(
    "/channels/silence/release",
    dependencies=[Depends(require_internal_auth)],
)
async def release_silence(
    req: SilenceToggleRequest,
    db: AsyncSession = Depends(get_db_session),
    tenant_id: str = Depends(get_tenant_id),
) -> dict[str, str]:
    await shared_silence_guard.release_silence(tenant_id, req.platform, req.conversation_id)
    await persist_silence(db, tenant_id, req.platform, req.conversation_id, 0)
    return {"status": "resumed"}


class VisibleMessage(BaseModel):
    display_name: str = Field(default="", max_length=80)
    kind: str = Field(pattern="^(private|group)$")
    sender: str = Field(pattern="^[0-9]+$")
    peer: str = Field(pattern="^[0-9]+$")
    self_id: str
    text: str = Field(min_length=1, max_length=8000)
    message_id: str = Field(min_length=1, max_length=128)


@router.post("/channels/uia/events", dependencies=[Depends(require_internal_auth)])
async def uia_event(
    event: VisibleMessage,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
):
    if event.self_id not in ids(settings.qq_self_ids) or (
        event.kind == "private" and event.sender not in {event.peer, event.self_id}
    ):
        raise HTTPException(422, "Unverified desktop identity")
    adapter = OneBotV11Adapter()
    msg = await adapter.parse_inbound(
        {
            "post_type": "message_sent" if event.sender == event.self_id else "message",
            "message_type": event.kind,
            "message_id": event.message_id,
            "user_id": event.sender,
            "self_id": event.self_id,
            "target_id": event.peer,
            "group_id": event.peer,
            "message": [{"type": "text", "data": {"text": event.text}}],
        },
        default_tenant_id=settings.default_tenant_id,
    )
    msg.adapter_name = "qq_uia"
    msg.sender_name = event.display_name or None
    reason = await ingest(session, msg, settings)
    if reason:
        return {"status": reason}

    @asynccontextmanager
    async def borrowed():
        yield session

    handler = ChannelOrchestrator(
        silence_guard=shared_silence_guard,
        erp_factory=lambda db: BuiltInERPConnector(session=db),
        session_factory=borrowed,
        adapter_resolver=lambda _: adapter,
    )
    return await handler.handle_inbound(msg, immediate=True)

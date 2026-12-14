"""Omnichannel auto-reply orchestrator connecting LangBot/QQ -> Guards -> CSAgent -> Reply."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.agents.cs_agent import CSAgent
from erp_agent.channels.guards import AggregatedMessage, HumanTakeoverGuard, MessageDebouncer
from erp_agent.db.models import ConversationTurn
from erp_agent.ports.channel import (
    BaseChannelAdapter,
    ChannelDeliveryReceipt,
    ChannelMessage,
    ChannelPlatform,
    ChannelReply,
)
from erp_agent.ports.erp import BaseERPConnector


@dataclass(frozen=True)
class InboundHandlingResult:
    status: str  # "replied" | "buffered" | "silenced" | "human_takeover_activated"
    reply_text: str | None = None
    silence_remaining_seconds: int = 0
    buffered_count: int = 0
    receipt: ChannelDeliveryReceipt | None = None
    turn_id: str | None = None


class ChannelOrchestrator:
    """Coordinates human takeover silence guard, 2.5s debounce, CSAgent, and outbound reply."""

    def __init__(
        self,
        *,
        silence_guard: HumanTakeoverGuard,
        debounce_seconds: float = 2.5,
        erp_factory: Callable[[AsyncSession], BaseERPConnector],
        session_factory: Callable[[], Any],
        adapter_resolver: Callable[[str], BaseChannelAdapter],
        llm: Any | None = None,
    ) -> None:
        self._silence_guard = silence_guard
        self._erp_factory = erp_factory
        self._session_factory = session_factory
        self._adapter_resolver = adapter_resolver
        self._llm = llm
        self._debouncer = MessageDebouncer(
            debounce_seconds=debounce_seconds,
            on_flush=self._process_aggregated,
        )

    async def handle_inbound(
        self,
        msg: ChannelMessage,
        *,
        immediate: bool = False,
    ) -> InboundHandlingResult:
        # 1. Human agent spoke in this conversation -> 30-min silence guard + capture edit!
        if msg.is_from_human_agent:
            ttl = await self._silence_guard.activate_silence(
                msg.tenant_id, msg.platform.value, msg.conversation_id
            )
            turn_id = await self._record_human_override(msg)
            return InboundHandlingResult(
                status="human_takeover_activated",
                silence_remaining_seconds=ttl,
                turn_id=turn_id,
            )

        # 2. Check if AI is currently silenced for this conversation
        silenced, remaining = await self._silence_guard.is_silenced(
            msg.tenant_id, msg.platform.value, msg.conversation_id
        )
        if silenced:
            turn_id = await self._record_silenced_customer_turn(msg)
            return InboundHandlingResult(
                status="silenced",
                silence_remaining_seconds=remaining,
                turn_id=turn_id,
            )

        # 3. Immediate mode (used for synchronous API testing) vs 2.5s debounce window
        if immediate:
            agg = AggregatedMessage(
                tenant_id=msg.tenant_id,
                platform=msg.platform.value,
                adapter_name=msg.adapter_name,
                conversation_id=msg.conversation_id,
                external_user_id=msg.external_user_id,
                sender_name=msg.sender_name,
                is_group=msg.is_group,
                merged_text=msg.text.strip(),
                media_urls=list(msg.media_urls),
                message_ids=[msg.external_message_id],
            )
            return await self._process_aggregated(agg)

        count = await self._debouncer.push(msg)
        return InboundHandlingResult(status="buffered", buffered_count=count)

    async def flush_pending(self) -> None:
        await self._debouncer.flush_now()

    async def _process_aggregated(self, agg: AggregatedMessage) -> InboundHandlingResult:
        # Re-check silence guard right before replying in case a human joined during debounce
        silenced, remaining = await self._silence_guard.is_silenced(
            agg.tenant_id, agg.platform, agg.conversation_id
        )
        if silenced:
            return InboundHandlingResult(
                status="silenced",
                silence_remaining_seconds=remaining,
            )

        async with self._session_factory() as session:
            erp = self._erp_factory(session)
            agent = CSAgent(
                tenant_id=agg.tenant_id,
                erp=erp,
                session=session,
                llm=self._llm,
            )
            state = await agent.run(
                platform=agg.platform,
                external_user_id=agg.external_user_id,
                user_text=agg.merged_text,
            )
            reply_text = str(state.get("reply_text") or "").strip()
            customer_profile = state.get("customer_profile")

            turn = ConversationTurn(
                tenant_id=agg.tenant_id,
                platform=agg.platform,
                conversation_id=agg.conversation_id,
                external_user_id=agg.external_user_id,
                customer_id=customer_profile["id"] if customer_profile else None,
                user_message=agg.merged_text,
                ai_draft=reply_text,
                final_reply=reply_text,
                is_human_takeover=False,
                suppressed_by_silence=False,
                metadata_json={
                    "message_ids": agg.message_ids,
                    "media_urls": agg.media_urls,
                    "tools_called": state.get("tools_called", []),
                },
            )
            session.add(turn)
            await session.commit()
            await session.refresh(turn)

        adapter = self._adapter_resolver(agg.adapter_name)
        receipt = await adapter.send_reply(
            ChannelReply(
                tenant_id=agg.tenant_id,
                platform=ChannelPlatform(agg.platform),
                conversation_id=agg.conversation_id,
                recipient_external_id=agg.external_user_id,
                text=reply_text,
                reply_to_message_id=agg.message_ids[-1] if agg.message_ids else None,
            )
        )
        return InboundHandlingResult(
            status="replied",
            reply_text=reply_text,
            receipt=receipt,
            turn_id=turn.id,
        )

    async def _record_human_override(self, msg: ChannelMessage) -> str:
        async with self._session_factory() as session:
            latest = await session.scalar(
                select(ConversationTurn)
                .where(
                    ConversationTurn.tenant_id == msg.tenant_id,
                    ConversationTurn.platform == msg.platform.value,
                    ConversationTurn.conversation_id == msg.conversation_id,
                )
                .order_by(ConversationTurn.created_at.desc())
                .limit(1)
            )
            if latest is not None and latest.human_edited_reply is None:
                latest.human_edited_reply = msg.text.strip()
                latest.final_reply = msg.text.strip()
                latest.is_human_takeover = True
                latest.learned_at = None  # Re-queue for offline self-learning from human edit
                await session.commit()
                return latest.id

            turn = ConversationTurn(
                tenant_id=msg.tenant_id,
                platform=msg.platform.value,
                conversation_id=msg.conversation_id,
                external_user_id=msg.external_user_id,
                user_message="",
                human_edited_reply=msg.text.strip(),
                final_reply=msg.text.strip(),
                is_human_takeover=True,
                suppressed_by_silence=False,
            )
            session.add(turn)
            await session.commit()
            await session.refresh(turn)
            return turn.id

    async def _record_silenced_customer_turn(self, msg: ChannelMessage) -> str:
        async with self._session_factory() as session:
            turn = ConversationTurn(
                tenant_id=msg.tenant_id,
                platform=msg.platform.value,
                conversation_id=msg.conversation_id,
                external_user_id=msg.external_user_id,
                user_message=msg.text.strip(),
                is_human_takeover=False,
                suppressed_by_silence=True,
                metadata_json={"message_id": msg.external_message_id},
            )
            session.add(turn)
            await session.commit()
            await session.refresh(turn)
            return turn.id

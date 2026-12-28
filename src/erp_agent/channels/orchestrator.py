"""Omnichannel auto-reply orchestrator connecting LangBot/QQ -> Guards -> CSAgent -> Reply."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.agents.cs_agent import CSAgent
from erp_agent.channels.approved_reply import allowed
from erp_agent.channels.delivery_policy import (
    cooling_down,
    decide,
    muted,
    persist_silence,
    sensitive,
    specialist_draft,
)
from erp_agent.channels.guards import AggregatedMessage, HumanTakeoverGuard, MessageDebouncer
from erp_agent.channels.ingestion import token
from erp_agent.core.config import get_settings
from erp_agent.db.models import ConversationTurn, RawMessage, ReplyDraft
from erp_agent.learning.feedback import associate, record
from erp_agent.learning.pii_redactor import redact_pii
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
        faq_policy: Callable | None = None,
        allow_faq_delivery: bool = False,
    ) -> None:
        self._silence_guard = silence_guard
        self._erp_factory = erp_factory
        self._session_factory = session_factory
        self._adapter_resolver = adapter_resolver
        self._llm = llm
        self._faq_policy = faq_policy
        self._allow_faq_delivery = allow_faq_delivery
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
        msg.text = redact_pii(msg.text).redacted_text
        # 1. Human agent spoke in this conversation -> 30-min silence guard + capture edit!
        if msg.is_from_human_agent:
            ttl = await self._silence_guard.activate_silence(
                msg.tenant_id, msg.platform.value, msg.conversation_id
            )
            async with self._session_factory() as db:
                await persist_silence(
                    db, msg.tenant_id, msg.platform.value, msg.conversation_id, ttl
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

        if get_settings().qq_reply_mode == "observe":
            return InboundHandlingResult(status="observed")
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
            if await muted(session, agg):
                return InboundHandlingResult(status="silenced")
            policy = None
            if self._faq_policy:
                policy = await self._faq_policy(
                    session,
                    agg.tenant_id,
                    agg.merged_text,
                    group=agg.is_group,
                    mentioned=agg.mentioned,
                    plain=agg.plain and not agg.media_urls,
                )
                if policy.decision == "ignore":
                    return InboundHandlingResult(status="collected")
            erp = self._erp_factory(session)
            from erp_agent.channels import case_memory
            from erp_agent.llm import OpenAIProvider

            case = {}
            case_reply = None
            if (
                agg.tenant_id == "nap-trial"
                and get_settings().trial_doubao
                and agg.adapter_name == "onebot_v11"
                and not agg.is_group
            ):
                case = await case_memory.recall(session, agg, agg.merged_text)
                if (
                    case
                    and case_memory.facts(agg.merged_text)[1]
                    and not sensitive(agg.merged_text)
                ):
                    case_reply = await case_memory.confirm(
                        session,
                        OpenAIProvider(session, get_settings()),
                        case,
                        agg.merged_text,
                        agg.external_user_id,
                    )
            agent = CSAgent(
                tenant_id=agg.tenant_id,
                erp=erp,
                session=session,
                llm=self._llm,
                private_case=case,
                private_draft=(
                    agg.adapter_name == "qq_uia"
                    or (get_settings().trial_doubao and agg.tenant_id == "nap-trial")
                )
                and not agg.is_group,
            )
            if case_reply:
                state = {
                    "reply_text": case_memory.REPLIES[case_reply],
                    "draft_source": "豆包复核 · 故障登记",
                }
            elif (
                policy
                and agg.tenant_id == "nap-trial"
                and policy.decision == "draft"
                and policy.answer
                and not policy.document
                and not case
            ):
                state = {"reply_text": policy.answer, "draft_source": "本地追问 · 需人工核实"}
            elif policy and (
                policy.decision == "match"
                or (
                    agg.tenant_id == "nap-trial"
                    and policy.decision == "draft"
                    and policy.document
                    and policy.answer
                )
            ):
                state = {
                    "reply_text": policy.answer,
                    "draft_source": "已审核问答原文"
                    if policy.decision == "match"
                    else policy.reason,
                    "static_hits": [
                        {
                            "id": policy.document,
                            "content": policy.answer,
                            "score": policy.score,
                            "source_type": "approved",
                        }
                    ],
                }
            else:
                state = (
                    {}
                    if sensitive(agg.merged_text) or (policy and policy.decision == "human")
                    else await agent.run(
                        platform=agg.platform,
                        external_user_id=agg.external_user_id,
                        user_text=agg.merged_text,
                    )
                )
            reply_text = str(state.get("reply_text") or "").strip()
            customer_profile = state.get("customer_profile")
            reply_text = redact_pii(reply_text).redacted_text
            if agg.is_group and (state.get("orders") or state.get("price_quotes")):
                reply_text = ""
            status, score = decide(agg, state, reply_text)
            if policy:
                if policy.decision == "human":
                    status = "handoff"
                elif (
                    policy.decision == "match"
                    and self._allow_faq_delivery
                    and allowed(agg, get_settings())
                    and policy.answer == reply_text
                    and status != "handoff"
                ):
                    status = "sending"
                elif status == "sending":
                    status = "draft"
            reason, reply_text = specialist_draft(agg, state, status, score, reply_text)
            if case and status != "sending":
                from erp_agent.learning.qq_semantic import contact_request

                if case_reply:
                    reply_text = case_memory.REPLIES[case_reply]
                elif (
                    agg.tenant_id == "nap-trial"
                    and status == "draft"
                    and policy
                    and policy.document
                    and contact_request(agg.merged_text)
                    and reply_text.startswith("请在当前私聊中说明掌机型号和遇到的问题，")
                ):
                    reason = "客户希望联系人工，已有排查记录"
                    reply_text = reply_text.replace(
                        "请在当前私聊中说明掌机型号和遇到的问题，",
                        "在当前私聊里就可以联系人工客服。之前提供的情况已记录，",
                        1,
                    )
                    state["draft_source"] = "已审核联系流程 · 保留已有排查记录"
                elif state.get("draft_source") == "豆包追问" and status != "handoff":
                    reply_text = case_memory.REPLIES[case_memory.missing(case)]
                elif reason or "请在当前私聊中说明掌机型号" in reply_text:
                    reason = reason or "已有排查记录，需人工核实"
                    reply_text = "已记录您提供的情况，需要人工客服进一步核实。"
            if status == "sending":
                # Never automatically forward a generated paraphrase or ERP context.
                reply_text = redact_pii(state["static_hits"][0]["content"]).redacted_text

            turn = ConversationTurn(
                tenant_id=agg.tenant_id,
                platform=agg.platform,
                conversation_id=agg.conversation_id,
                external_user_id=agg.external_user_id,
                customer_id=customer_profile["id"] if customer_profile else None,
                user_message=agg.merged_text,
                ai_draft=reply_text,
                final_reply=None,
                is_human_takeover=False,
                suppressed_by_silence=False,
                metadata_json={
                    "case_summary": case_memory.summary(case),
                    "message_ids": agg.message_ids,
                    "reply_policy": policy.reason if policy else None,
                    "adapter": agg.adapter_name,
                    "tools_called": state.get("tools_called", []),
                    "draft_source": state.get("draft_source")
                    if reason is None
                    or (
                        not agg.is_group
                        and (
                            reply_text.endswith(("？", "?"))
                            or reason == "客户希望联系人工，已有排查记录"
                        )
                    )
                    else None,
                    "needs_human": bool(reason),
                    "human_reason": reason,
                    "qq_label": redact_pii(agg.sender_name or "").redacted_text[:80]
                    if reason
                    else None,
                },
            )
            session.add(turn)
            await session.flush()
            draft = ReplyDraft(
                id=turn.id,
                tenant_id=agg.tenant_id,
                adapter=agg.adapter_name,
                status=status,
                score=score,
                evidence=[h["id"] for h in state.get("static_hits", []) if "id" in h],
            )
            session.add(draft)
            await session.commit()
            receipt = None
            if status == "sending":
                stale = False
                if policy:
                    session.expire_all()
                    fresh = await self._faq_policy(
                        session,
                        agg.tenant_id,
                        agg.merged_text,
                        group=agg.is_group,
                        mentioned=agg.mentioned,
                        plain=agg.plain,
                    )
                    await session.refresh(turn)
                    await session.refresh(draft)
                    stale = fresh != policy or not allowed(agg, get_settings())
                stopped, _ = await self._silence_guard.is_silenced(
                    agg.tenant_id, agg.platform, agg.conversation_id
                )
                if stale or await cooling_down(session, agg, turn.id):
                    status = "draft"
                elif stopped or await muted(session, agg):
                    status = "silenced"
                else:
                    try:
                        receipt = await self._adapter_resolver(agg.adapter_name).send_reply(
                            ChannelReply(
                                tenant_id=agg.tenant_id,
                                platform=ChannelPlatform(agg.platform),
                                conversation_id=agg.conversation_id,
                                recipient_external_id=agg.external_user_id,
                                text=reply_text,
                                reply_to_message_id=agg.message_ids[-1],
                            )
                        )
                    except (TimeoutError, OSError, httpx.HTTPError, ValueError):
                        status = "unknown"
                    else:
                        ref = receipt.external_message_id
                        if receipt.accepted and ref and "dryrun:" not in ref:
                            status = "replied"
                            draft.receipt = ref
                            turn.final_reply = reply_text
                        else:
                            status = "failed"
                draft.status = status
                await session.commit()
            return InboundHandlingResult(
                status=status, reply_text=reply_text or None, receipt=receipt, turn_id=turn.id
            )

    async def _record_human_override(self, msg: ChannelMessage) -> str | None:
        async with self._session_factory() as db:
            turn, method = await associate(db, msg)
            if turn:
                # A captured edit goes through the turn once, not again via the raw message.
                cfg = get_settings()
                key = token(
                    cfg,
                    msg.tenant_id,
                    msg.adapter_name,
                    str(msg.raw_payload.get("self_id") or ""),
                    msg.conversation_id,
                )
                raw = await db.get(RawMessage, token(cfg, key, msg.external_message_id))
                if raw:
                    raw.processed = True
            await record(db, msg.tenant_id, turn, msg.text, method)
            await db.commit()
            return turn.id if turn else None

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
                metadata_json={
                    "message_ids": [msg.external_message_id],
                    "adapter": msg.adapter_name,
                },
            )
            session.add(turn)
            await session.commit()
            await session.refresh(turn)
            return turn.id

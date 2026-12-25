"""Consent, identity and deduplication precede reply policy."""

import hashlib
import hmac
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.core.config import Settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import ConversationTurn, RawMessage, ReplyDraft, TrialMessageRef
from erp_agent.learning.pii_redactor import redact_pii
from erp_agent.ports.channel import ChannelMessage


def ids(values: str) -> set[str]:
    return {v.strip() for v in values.split(",") if v.strip()}


def token(cfg: Settings, *parts: str) -> str:
    return hmac.new(
        cfg.internal_api_key.encode(), "\0".join(parts).encode(), hashlib.sha256
    ).hexdigest()


def references(payload: dict) -> tuple[str, set[str]]:
    msg = payload.get("message")
    mentions = set()
    quote = ""
    if isinstance(msg, list):
        for segment in msg:
            data = segment.get("data") or {}
            if segment.get("type") == "reply":
                quote = str(data.get("id") or "")
            if segment.get("type") == "at":
                mentions.add(str(data.get("qq") or ""))
    else:
        raw = str(msg or payload.get("raw_message") or "")
        mentions.update(re.findall(r"\[CQ:at,qq=([^,\]]+)", raw))
        ref = re.search(r"\[CQ:reply,id=([^,\]]+)", raw)
        quote = ref[1] if ref else ""
    return quote, mentions


async def ingest(db: AsyncSession, msg: ChannelMessage, cfg: Settings) -> str | None:
    data = msg.raw_payload
    sender = msg.external_user_id
    peer = msg.conversation_id.partition(":")[2]
    self_id = str(data.get("self_id") or "")
    denied = ids(cfg.qq_internal_ids) | ids(cfg.qq_system_ids)
    if not sender or sender in denied or (not msg.is_group and peer in denied):
        return "excluded"
    if msg.is_group and peer not in ids(cfg.qq_allowed_group_ids):
        return "excluded_group"
    if (data.get("sender") or {}).get("bot") or (sender == self_id and not msg.is_from_human_agent):
        return "ignored_echo"
    if msg.is_from_human_agent and not msg.is_group and not data.get("target_id"):
        return "missing_target"
    if msg.is_from_human_agent and await db.scalar(
        select(ReplyDraft.id)
        .join(ConversationTurn)
        .where(
            ReplyDraft.tenant_id == msg.tenant_id,
            ReplyDraft.adapter == msg.adapter_name,
            ReplyDraft.receipt == msg.external_message_id,
            ConversationTurn.conversation_id == msg.conversation_id,
        )
    ):
        return "ignored_echo"
    quote, mentions = references(data)
    if not msg.text.strip() and not msg.is_from_human_agent and not msg.media_urls:
        return "ignored_empty"
    staff = ids(cfg.qq_self_ids) | ids(cfg.qq_staff_ids)
    human = (
        msg.is_from_human_agent
        or sender in staff
        or (
            msg.is_group
            and cfg.qq_trust_group_admins
            and (data.get("sender") or {}).get("role") in {"admin", "owner"}
        )
    )
    if not msg.is_group and sender in staff and not msg.is_from_human_agent:
        return "excluded"
    msg.is_from_human_agent = human
    learn = cfg.learning_enabled and (msg.is_group or cfg.qq_learn_private)
    now = utcnow()
    key = token(cfg, msg.tenant_id, msg.adapter_name, self_id, msg.conversation_id)
    mid = token(cfg, key, msg.external_message_id)
    msg.text = redact_pii(msg.text).redacted_text
    role = "staff" if human else "customer"
    if learn and msg.is_group and cfg.trial_group_analysis and msg.tenant_id == "nap-trial":
        from erp_agent.learning.trial_privacy import scrub

        msg.text = scrub(msg.text)
        role = "group_peer"
        if sender in staff:
            role = "group_staff"
        elif (data.get("sender") or {}).get("role") in ("admin", "owner"):
            role = "group_admin"
    elif learn and msg.is_group and not human:
        from erp_agent.learning.pipeline import peer_answer

        if peer_answer(msg.text):
            role = "peer_answer"
    sent = datetime.fromtimestamp(data["time"], UTC) if data.get("time") else now
    await db.execute(delete(RawMessage).where(RawMessage.expires_at <= now))
    quote_key = token(cfg, key, quote) if quote else None
    collision = None
    if msg.tenant_id == "nap-trial" and msg.adapter_name == "onebot_v11" and learn:
        # Napuketto can recycle short IDs after reconnect. Keep legacy IDs
        # addressable and resolve quotes against the most recent preceding use.
        if quote_key:
            resolved = await db.scalar(
                select(RawMessage.id)
                .outerjoin(TrialMessageRef, TrialMessageRef.id == RawMessage.id)
                .where(
                    RawMessage.conversation_key == key,
                    RawMessage.sent_at <= sent,
                    (RawMessage.id == quote_key) | (TrialMessageRef.original == quote_key),
                )
                .order_by(RawMessage.sent_at.desc(), RawMessage.created_at.desc())
                .limit(1)
            )
            quote_key = resolved or quote_key
        old = await db.get(RawMessage, mid)
        who = token(cfg, key, sender)
        if old:
            same_time = not data.get("time") or old.sent_at.replace(tzinfo=UTC) == sent
            if same_time and old.sender_key == who and old.body == msg.text:
                return "duplicate"
        alternate = token(cfg, mid, "v2", who, str(data.get("time") or ""), msg.text)
        if await db.get(RawMessage, alternate):
            return "duplicate"
        if old:
            collision, mid = mid, alternate
    db.add(
        RawMessage(
            id=mid,
            tenant_id=msg.tenant_id,
            conversation_key=key,
            sender_key=token(cfg, key, sender),
            role=role,
            body=msg.text if learn else "",
            processed=not learn,
            quote_key=quote_key,
            mentions=[token(cfg, key, v) for v in mentions],
            sent_at=sent,
            expires_at=now + timedelta(days=cfg.learning_raw_retention_days),
        )
    )
    try:
        if collision:
            await db.flush()
            db.add(TrialMessageRef(id=mid, original=collision))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if await db.get(RawMessage, mid):
            return "duplicate"
        raise
    if msg.is_group and not human and (not self_id or self_id not in mentions):
        return "collected" if learn else "ignored_group_without_at"
    return None

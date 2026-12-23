from datetime import timedelta

from sqlalchemy import select

from erp_agent.channels.ingestion import references
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import ConversationTurn, Feedback, ReplyDraft
from erp_agent.learning.pii_redactor import redact_pii


async def associate(db, msg):
    quote, mentions = references(msg.raw_payload)
    pairs = (
        await db.execute(
            select(ConversationTurn, ReplyDraft.receipt)
            .outerjoin(ReplyDraft)
            .where(
                ConversationTurn.tenant_id == msg.tenant_id,
                ConversationTurn.conversation_id == msg.conversation_id,
                ConversationTurn.platform == msg.platform.value,
                ConversationTurn.created_at
                >= utcnow() - timedelta(seconds=get_settings().learning_pair_window_seconds),
            )
        )
    ).all()
    candidates = [
        (t, ref) for t, ref in pairs if t.metadata_json.get("adapter") == msg.adapter_name
    ]
    if quote:
        found = [
            t
            for t, ref in candidates
            if ref == quote or quote in t.metadata_json.get("message_ids", [])
        ]
        method = "quote"
    elif mentions:
        found = [t for t, _ in candidates if t.external_user_id in mentions]
        method = "mention"
    elif not msg.is_group:
        found = [t for t, _ in candidates if not t.is_human_takeover]
        method = "single_private"
    else:
        found = []
        method = "unresolved"
    return (found[0], method) if len(found) == 1 else (None, "unresolved")


async def record(db, tenant, turn, text, method):
    clean = redact_pii(text).redacted_text.strip()
    if turn:
        draft = await db.get(ReplyDraft, turn.id)
        if draft and draft.status != "replied":
            draft.status = "edited" if clean != turn.ai_draft else "adopted"
        turn.is_human_takeover = True
        turn.final_reply = turn.human_edited_reply = clean
        turn.learned_at = None
        if not get_settings().qq_learn_private and not turn.conversation_id.startswith("group:"):
            turn.metadata_json = {**turn.metadata_json, "skip_learning": True}
    db.add(
        Feedback(
            tenant_id=tenant,
            turn_id=turn.id if turn else None,
            method=method,
            correction=clean,
            original=(turn.ai_draft or "") if turn else "",
        )
    )

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.channels.delivery_policy import persist_silence
from erp_agent.core.config import get_settings
from erp_agent.db.models import ConversationTurn, ReplyDraft
from erp_agent.db.session import get_db_session
from erp_agent.learning.feedback import record

router = APIRouter(prefix="/drafts", dependencies=[Depends(require_internal_auth)])


class FinalAnswer(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@router.get("")
async def drafts(
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
    pending_human: bool = False,
):
    filters = [ConversationTurn.tenant_id == tenant, ReplyDraft.tenant_id == tenant]
    if pending_human:
        filters.append(ConversationTurn.metadata_json["needs_human"].as_boolean().is_(True))
    rows = await db.execute(
        select(ConversationTurn, ReplyDraft)
        .join(ReplyDraft)
        .where(*filters)
        .order_by(
            ConversationTurn.created_at.asc()
            if pending_human
            else ConversationTurn.created_at.desc()
        )
        .limit(200)
    )
    return [
        dict(
            id=t.id,
            question=t.user_message,
            case_summary=t.metadata_json.get("case_summary"),
            answer=t.final_reply or t.ai_draft,
            conversation=t.conversation_id,
            adapter=d.adapter,
            draft_source=t.metadata_json.get("draft_source") if not t.final_reply else None,
            status=d.status,
            needs_human=t.metadata_json.get("needs_human", False),
            reply_policy=t.metadata_json.get("reply_policy"),
            human_reason=t.metadata_json.get("human_reason"),
            qq_label=t.metadata_json.get("qq_label"),
            qq_number=t.external_user_id
            if d.adapter in ("onebot_v11", "qq_uia") and t.external_user_id.isdigit()
            else None,
            score=d.score,
            evidence=d.evidence,
            created_at=t.created_at,
        )
        for t, d in rows
    ]


@router.post("/{key}/resolve")
async def resolve(
    key: str, tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)
):
    from erp_agent.db.base import utcnow

    turn = await db.get(ConversationTurn, key)
    if not turn or turn.tenant_id != tenant or not turn.metadata_json.get("needs_human"):
        raise HTTPException(404)
    turn.metadata_json = {
        **turn.metadata_json,
        "needs_human": False,
        "resolved_at": utcnow().isoformat(),
    }
    await db.commit()
    return {"status": "resolved"}


@router.post("/{key}/feedback")
async def feedback(
    key: str,
    answer: FinalAnswer,
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
):
    turn = await db.get(ConversationTurn, key)
    if not turn or turn.tenant_id != tenant or not answer.text.strip():
        raise HTTPException(404)
    await record(db, tenant, turn, answer.text, "draft_id")
    await persist_silence(
        db,
        tenant,
        turn.platform,
        turn.conversation_id,
        get_settings().human_takeover_silence_seconds,
    )
    return {"status": "recorded"}


@router.get("/metrics")
async def metrics(
    request: Request,
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
):
    import re
    from collections import Counter
    from datetime import timedelta

    from sqlalchemy import func

    from erp_agent.db.base import utcnow
    from erp_agent.db.models import KnowledgeDocument, Usage

    since = utcnow() - timedelta(days=7)
    rows = (
        await db.execute(
            select(ConversationTurn, ReplyDraft)
            .join(ReplyDraft)
            .where(ConversationTurn.tenant_id == tenant, ConversationTurn.created_at >= since)
        )
    ).all()
    replied = [t for t, d in rows if d.status == "replied"]
    corrected = sum(
        bool(t.human_edited_reply and t.human_edited_reply != t.ai_draft) for t in replied
    )
    misses = Counter(
        re.sub(r"[？?！!，。\s]+", "", t.user_message.lower())[:120]
        for t, d in rows
        if d.score < get_settings().rag_auto_threshold and d.status != "handoff" and t.user_message
    )
    docs = await db.scalar(
        select(func.count())
        .select_from(KnowledgeDocument)
        .where(
            KnowledgeDocument.tenant_id == tenant,
            KnowledgeDocument.is_active.is_(True),
            KnowledgeDocument.source_type.in_(("approved", "manual")),
        )
    )
    tokens, cost = (
        await db.execute(
            select(func.sum(Usage.tokens), func.sum(Usage.cost)).where(
                Usage.tenant_id == tenant, Usage.created_at >= since
            )
        )
    ).one()
    gate = getattr(request.app.state, "friend_test", None)
    return dict(
        friend_test=gate.status() if tenant == "nap-trial" and gate else None,
        total=len(rows),
        auto=len(replied) / max(1, len(rows)),
        corrected=corrected / max(1, len(replied)),
        handoff=sum(
            bool(t.metadata_json.get("human_reason")) or d.status == "handoff" for t, d in rows
        )
        / max(1, len(rows)),
        unanswered=misses.most_common(20),
        documents=docs,
        tokens=tokens or 0,
        trial_doubao=get_settings().trial_doubao,
        cost=cost,
        mode=get_settings().qq_reply_mode
        if get_settings().auto_reply_enabled
        else ("observe" if get_settings().qq_reply_mode == "observe" else "draft"),
    )

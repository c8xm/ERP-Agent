"""Read only explicitly typed group events, create review rows only."""

import hashlib
import json
from datetime import UTC, timedelta

from sqlalchemy import exists, select

from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, RawMessage
from erp_agent.db.models import GroupInsight as Insight
from erp_agent.learning.faq import attach, equivalent
from erp_agent.learning.group_triage import TENANT, Tag, classify, safe_line
from erp_agent.learning.pipeline import reusable
from erp_agent.llm import OpenAIProvider

TRUST = {
    "group_staff": ("官方账号", 0.95),
    "group_admin": ("群管理", 0.75),
    "group_peer": ("群友经验", 0.55),
}


def aware(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


async def import_legacy(db):
    # A peer_answer role was assigned only on the group branch of ingestion.
    groups = select(RawMessage.conversation_key).where(
        RawMessage.tenant_id == TENANT, RawMessage.role == "peer_answer"
    )
    rows = (
        await db.scalars(
            select(RawMessage).where(
                RawMessage.tenant_id == TENANT,
                RawMessage.conversation_key.in_(groups),
                RawMessage.role.in_(("peer_answer", "customer", "staff")),
                RawMessage.expires_at > utcnow(),
            )
        )
    ).all()
    for row in rows:
        row.role = "group_staff" if row.role == "staff" else "group_peer"
    await db.commit()
    return len(rows)


def match(row, tag, earlier, window):
    if not tag.target:
        return None
    q = earlier[tag.target - 1]
    if (
        q.kind != "Q"
        or q.sender_key == row.sender_key
        or q.conversation_key != row.conversation_key
    ):
        return None
    if row.quote_key and q.id != row.quote_key:
        return None
    if not row.quote_key and row.mentions and q.sender_key not in row.mentions:
        return None
    seconds = (aware(row.sent_at) - aware(q.sent_at)).total_seconds()
    if seconds < 0 or (not row.quote_key and seconds > window):
        return None
    if q.product.startswith("KT") and tag.product.startswith("KT"):
        if q.product.split()[0] != tag.product.split()[0]:
            return None
        if " " in q.product and " " in tag.product and q.product != tag.product:
            return None
    return q


async def link(db, row, item, q, answer):
    from erp_agent.learning.product_focus import eligible_pair

    if not eligible_pair(q.summary, answer):
        return
    # Use the actual sanitized evidence, never publish model inventions.
    if not reusable(q.summary, answer):
        return
    key = hashlib.sha256(json.dumps([TENANT, q.summary.strip("？? "), answer]).encode()).hexdigest()
    item.question_id = q.id
    item.candidate_id = key
    item.product, item.category = q.product, q.category
    rows = await db.scalars(select(Candidate).where(Candidate.tenant_id == TENANT))
    if duplicate := equivalent(rows, q.summary, answer):
        attach(duplicate, [q.id, row.id])
        item.candidate_id = duplicate.id
        return
    if not await db.get(Candidate, key):
        db.add(
            Candidate(
                id=key,
                tenant_id=TENANT,
                question=q.summary,
                answer=answer,
                confidence=TRUST[row.role][1],
                sources=[q.id, row.id, "豆包整理", item.source, q.product, q.category],
            )
        )
        await db.flush()


async def study(db, cfg, provider=None):
    if not (
        cfg.trial_group_analysis
        and cfg.trial_doubao
        and cfg.learning_enabled
        and cfg.default_tenant_id == TENANT
    ):
        return 0
    pending = (
        select(RawMessage)
        .where(
            RawMessage.tenant_id == TENANT,
            RawMessage.role.in_(list(TRUST)),
            RawMessage.expires_at > utcnow(),
            ~exists().where(Insight.id == RawMessage.id),
        )
        .order_by(RawMessage.sent_at, RawMessage.created_at)
    )
    first = await db.scalar(pending.limit(1))
    if not first:
        return 0
    group = first.conversation_key
    rows = (await db.scalars(pending.where(RawMessage.conversation_key == group).limit(5))).all()
    earlier = (
        await db.scalars(
            select(Insight)
            .where(
                Insight.tenant_id == TENANT,
                Insight.conversation_key == group,
                Insight.kind == "Q",
                Insight.sent_at <= first.sent_at,
                Insight.sent_at >= aware(first.sent_at) - timedelta(days=30),
                (
                    Insight.sent_at
                    >= aware(first.sent_at) - timedelta(seconds=cfg.learning_pair_window_seconds)
                )
                | Insight.id.in_([r.quote_key for r in rows if r.quote_key]),
            )
            .order_by(
                Insight.id.in_([r.quote_key for r in rows if r.quote_key]).desc(),
                Insight.sent_at.desc(),
            )
            .limit(8)
        )
    ).all()
    earlier = list(reversed(earlier))
    valid = [(r, t) for r in rows if (t := safe_line(r.body))]
    tags = {}
    if valid:
        model = provider or OpenAIProvider(db, cfg)
        context = [q.summary for q in earlier]
        try:
            results = await classify(model, group, context, [t for _, t in valid])
        except ValueError:
            if len(valid) == 1:
                raise
            # Retry a shorter batch without changing the input indices.
            valid = valid[:1]
            rows = rows[: rows.index(valid[0][0]) + 1]
            results = await classify(model, group, context, [valid[0][1]])
        tags = {r.id: (tag, t) for (r, t), tag in zip(valid, results, strict=True)}
    for row in rows:
        tag, text = tags.get(row.id, (Tag("blocked"), ""))
        item = Insight(
            id=row.id,
            tenant_id=TENANT,
            conversation_key=group,
            sender_key=row.sender_key if tag.kind == "Q" else "",
            sent_at=row.sent_at,
            kind=tag.kind,
            product=tag.product,
            category=tag.category,
            summary=tag.summary,
            source="未证实传闻" if tag.kind == "R" else TRUST[row.role][0],
        )
        if tag.kind == "A":
            question = match(row, tag, earlier, cfg.learning_pair_window_seconds)
            if question:
                await link(db, row, item, question, text)
        if text:
            earlier.append(item)
        row.processed = True
        db.add(item)
    await db.commit()
    return len(rows)

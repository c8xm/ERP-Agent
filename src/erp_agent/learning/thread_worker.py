"""Incremental second pass on already classified, deidentified trial group rows."""

import asyncio
import logging
import re
from datetime import timedelta

from sqlalchemy import exists, select

from erp_agent.db.base import utcnow
from erp_agent.db.models import GroupInsight, RawMessage, ThreadCheck
from erp_agent.db.session import get_session_factory
from erp_agent.learning.group_study import TRUST, aware
from erp_agent.learning.group_triage import TENANT, product
from erp_agent.learning.pipeline import is_question
from erp_agent.learning.thread_candidates import stage, verify
from erp_agent.learning.thread_review import SYSTEM, clean, decode, fingerprint, prompt
from erp_agent.llm import OpenAIProvider


def select_pairs(rows, new_ids, proposals):
    chosen = []
    taken = set()
    for q, answers, title, body in proposals:
        if taken.intersection([q, *answers]) or not any(rows[i][0].id in new_ids for i in answers):
            continue
        question, insight = rows[q]
        text = clean(question.body)
        if not (insight.kind == "Q" or is_question(text)):
            continue
        if any(rows[i][1].candidate_id or rows[i][1].question_id for i in [q, *answers]):
            continue
        if any(rows[i][1].kind in {"R", "Q", "blocked"} for i in answers):
            continue
        evidence = [clean(rows[i][0].body) for i in answers]
        if not all(evidence) or any(
            is_question(s) or re.search("不知道|瞎猜|开玩笑|不清楚", s) for s in evidence
        ):
            continue

        # Require literal supporting text for both ends. The model selects links,
        # but its paraphrase is never the evidence stored as an answer.
        def overlaps(a, b):
            return any(a[i : i + 2].lower() in b.lower() for i in range(len(a) - 1))

        if not overlaps(text, title) or not all(overlaps(s, body) for s in evidence):
            continue
        if any(rows[i][0].quote_key and rows[i][0].quote_key != question.id for i in answers):
            continue
        selection = [
            q,
            answers,
            text,
            "群内反馈(仅供参考):" + "。".join(evidence),
            product(text, "未知"),
            insight.category,
        ]
        try:
            verify(rows, selection)
        except ValueError:
            continue
        taken.update([q, *answers])
        chosen.append(selection)
    return chosen


async def review_once(db, cfg, provider=None):
    if not (
        cfg.default_tenant_id == TENANT
        and cfg.trial_group_analysis
        and cfg.trial_doubao
        and cfg.learning_enabled
        and cfg.qq_reply_mode == "draft"
        and not cfg.auto_reply_enabled
    ):
        return 0
    base = (
        select(RawMessage, GroupInsight)
        .join(GroupInsight, GroupInsight.id == RawMessage.id)
        .where(
            RawMessage.tenant_id == TENANT,
            GroupInsight.tenant_id == TENANT,
            RawMessage.role.in_(list(TRUST)),
            RawMessage.expires_at > utcnow(),
        )
    )
    pending = base.where(~exists().where(ThreadCheck.id == RawMessage.id)).order_by(
        RawMessage.created_at, RawMessage.id
    )
    first = await db.scalar(pending.limit(1))
    if first is None:
        return 0
    group = first.conversation_key
    batch = (await db.execute(pending.where(RawMessage.conversation_key == group).limit(24))).all()
    new_ids = {r.id for r, _ in batch}
    history = (
        await db.execute(
            base.where(
                RawMessage.conversation_key == group,
                RawMessage.sent_at
                >= min(aware(r.sent_at) for r, _ in batch) - timedelta(minutes=15),
                RawMessage.sent_at <= max(r.sent_at for r, _ in batch),
                exists().where(ThreadCheck.id == RawMessage.id),
            )
            .order_by(RawMessage.sent_at.desc())
            .limit(24)
        )
    ).all()
    rows = sorted(
        [(r, i) for r, i in [*history, *batch] if i.kind != "blocked" and clean(r.body)],
        key=lambda pair: (pair[0].sent_at, pair[0].created_at, pair[0].id),
    )
    choices = []
    if len(rows) > 1 and any(i.kind == "Q" or is_question(r.body) for r, i in rows):
        indices = list(range(len(rows)))
        model = provider or OpenAIProvider(db, cfg)
        result = await model.complete(TENANT, group, "thread_review", SYSTEM, prompt(rows, indices))
        if not result:
            return 0
        choices = select_pairs(rows, new_ids, decode(result, indices))
    db.add_all(ThreadCheck(id=key, tenant_id=TENANT) for key in new_ids)
    if choices:
        return await stage(db, rows, {"snapshot": fingerprint(rows), "selected": choices})
    await db.commit()
    return 0


async def run_reviews(cfg):
    factory = get_session_factory()
    while True:
        await asyncio.sleep(60)
        try:
            async with factory() as db:
                await review_once(db, cfg)
        except Exception as exc:
            logging.warning("Thread review deferred (%s)", type(exc).__name__)

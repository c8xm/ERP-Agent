"""Apply source-checked selections to the pending queue, never to published knowledge."""

import hashlib
import json
import re

from sqlalchemy import select

from erp_agent.db.models import Candidate
from erp_agent.learning.faq import attach, equivalent
from erp_agent.learning.group_study import TRUST, aware
from erp_agent.learning.group_triage import CATEGORIES, TENANT
from erp_agent.learning.pipeline import reusable
from erp_agent.learning.thread_review import clean, fingerprint


def verify(rows, selection):
    from erp_agent.learning.product_focus import eligible_pair

    q, answers, title, reply, product, category = selection
    if (
        not isinstance(answers, list)
        or not 1 <= len(answers) <= 10
        or any(type(i) is not int or not 0 <= i < len(rows) for i in [q, *answers])
        or answers != sorted(set(answers))
        or q >= answers[0]
        or category not in CATEGORIES
    ):
        raise ValueError("Invalid source indices")
    if any(
        not isinstance(s, str) or not s.strip() or len(s) > 250 or clean(s) != s
        for s in (title, reply, product)
    ) or not reusable(title, reply):
        raise ValueError("Not suitable for static knowledge")
    question, qi = rows[q]
    ids = {r.id for r, _ in rows}
    sources = [question.id]
    original = [clean(question.body)]
    trust = []
    for i in [q, *answers]:
        r, insight = rows[i]
        if (
            r.tenant_id != TENANT
            or insight.tenant_id != TENANT
            or r.id != insight.id
            or r.conversation_key != question.conversation_key
            or r.role not in TRUST
            or insight.kind == "blocked"
            or not clean(r.body)
        ):
            raise ValueError("Out of scope")
        if i == q:
            continue
        seconds = (aware(r.sent_at) - aware(question.sent_at)).total_seconds()
        if (
            r.sender_key == question.sender_key
            or seconds < 0
            or seconds > 900
            or (r.quote_key in ids and r.quote_key not in sources)
            or (r.mentions and question.sender_key not in r.mentions)
            or re.search(r"听说|据说|好像|猜测|没试过|传闻|不确定", r.body)
        ):
            raise ValueError("Insufficient evidence")
        sources.append(r.id)
        original.append(clean(r.body))
        trust.append(TRUST[r.role])

    if not eligible_pair(original[0], " ".join(original[1:])) or not eligible_pair(title, reply):
        raise ValueError("Unrelated or speculative")

    def numbers(s):
        return set(re.findall(r"\d+(?:\.\d+)?", s))

    if not numbers(title + reply + product).issubset(numbers(" ".join(original))):
        raise ValueError("Unsupported number or model")
    source, weight = min(trust, key=lambda v: v[1])
    return sources, source, min(weight, 0.55)


async def stage(db, rows, manifest):
    if fingerprint(rows) != manifest["snapshot"]:
        raise ValueError("Snapshot changed")
    count = 0
    existing = (await db.scalars(select(Candidate).where(Candidate.tenant_id == TENANT))).all()
    for selection in manifest["selected"]:
        sources, source, confidence = verify(rows, selection)
        q, answers, title, reply, product, category = selection
        if any(set(sources).issubset(set(x.sources)) for x in existing):
            continue
        if any(rows[i][1].candidate_id or rows[i][1].question_id for i in [q, *answers]):
            raise ValueError("Already paired")
        key = hashlib.sha256(json.dumps([TENANT, title.strip("？? "), reply]).encode()).hexdigest()
        candidate = Candidate(
            id=key,
            tenant_id=TENANT,
            question=title,
            answer=reply,
            sources=[*sources, "豆包整理", "上下文复核", source, product, category],
            status="pending",
            confidence=confidence,
        )
        if duplicate := equivalent(existing, title, reply):
            attach(duplicate, sources)
            key = duplicate.id
        elif any(x.id == key for x in existing):
            continue
        else:
            db.add(candidate)
            existing.append(candidate)
            count += 1
        question = rows[q][1]
        question.kind = "Q"
        question.summary = title
        question.product = product
        question.category = category
        for i in answers:
            row, answer = rows[i]
            answer.kind = "A"
            answer.source = TRUST[row.role][0]
            answer.summary = clean(row.body)[:240]
            answer.product = product
            answer.category = category
            answer.question_id = question.id
            answer.candidate_id = key
    await db.commit()
    return count

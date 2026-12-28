"""Recognize unanswered product topics without persisting chat excerpts."""

import hashlib
import re
from datetime import timedelta

from sqlalchemy import select

from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, RawMessage
from erp_agent.learning.faq import compact, identity
from erp_agent.learning.trial_privacy import scrub

TENANT = "nap-trial"
RULES = {
    "KOS 能否卸载并保留原有游戏数据？": r"卸载kos|kos.{0,6}卸载",
    "KOS 如何关闭自动存档？": r"kos.*(?:关|停用).*自动存档|kos.*自动存档.*(?:关|停用)",
    "KTR 双屏机型有镁合金外壳可选吗？": r"双屏.*有.*镁合金",
    "KTR 双屏镁合金版本的重量如何确认？": r"双屏.*镁合金.*(?:重|多少克)",
    "KTR 设备显示内存损耗指标时如何判断影响？": r"内存损耗.*(?:影响|意味|怎么)",
    "KTR 人工客服的服务时段是什么？": r"客服.*(?:下班|上班|服务时间|工作时间|几点)",
}


def missing_topic(value):
    text = compact(scrub(value))
    if "[" in text or not re.search(r"\?|能|如何|怎么|吗|多少|几点|啥|是否", text):
        return None
    hits = [title for title, pattern in RULES.items() if re.search(pattern, text)]
    return hits[0] if len(hits) == 1 else None


async def stage(db, questions):
    targets = {title for question in questions if (title := missing_topic(question))}
    if not targets:
        return 0
    existing = (await db.scalars(select(Candidate).where(Candidate.tenant_id == TENANT))).all()
    seen = {identity(row.question) for row in existing}
    ids = {row.id for row in existing}
    count = 0
    for title in sorted(targets):
        key = hashlib.sha256((TENANT + "/qq-gap/" + title).encode()).hexdigest()
        if key in ids or identity(title) in seen:
            continue
        db.add(
            Candidate(
                id=key,
                tenant_id=TENANT,
                question=title,
                answer="",
                status="pending",
                note="历史咨询 · 仅识别到问题，请核对适用机型并补充答案",
                confidence=0.0,
                sources=["本地识别 · 待补充"],
            )
        )
        count += 1
    if count:
        await db.commit()
    return count


async def scan_recent(db):
    rows = await db.scalars(
        select(RawMessage.body)
        .where(
            RawMessage.tenant_id == TENANT,
            RawMessage.role.in_(("group_peer", "customer")),
            RawMessage.created_at >= utcnow() - timedelta(hours=1),
            RawMessage.expires_at > utcnow(),
        )
        .order_by(RawMessage.created_at.desc())
        .limit(500)
    )
    return await stage(db, rows)

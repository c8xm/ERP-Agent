"""Stage KTR review material in the local trial only. Dry run unless --apply."""

import argparse
import asyncio
import hashlib
import re
from collections import Counter

from sqlalchemy import select

from erp_agent.db.models import Candidate, RawMessage
from erp_agent.db.session import get_engine, get_session_factory
from erp_agent.learning.faq import ENTRIES, identity, intent
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.pii_redactor import redact_pii
from erp_agent.learning.pipeline import reusable
from erp_agent.learning.thread_review import clean

# Topic signals provide questions only. Never infer compatibility from community chatter.
GAPS = {
    "KTR3 是否支持自备处理器定制整机？": r"ktr3.*(?:自备|提供).*8g3",
    "双屏方案能否使用众筹版主板？": r"双屏.*众筹.*主板",
    "KTR2 可以更换成 16:9 屏幕吗？": r"(?:kt-?)?r2.*16:\s*9.*屏",
    "KTR3 的双屏方案和宽屏方案在结构上有哪些差异？": r"ktr3.*双屏.*16:\s*9",
    "KOS 能否在不同设备之间同步游戏存档？": r"存档.*kos.*同步|kos.*同步.*存档",
    "KTR 主板是否提供 16 GB 运存搭配 512 GB 存储的版本？": r"16\s*\+\s*512.*主板",
    "KOS 与游典有什么关系？": r"kos.*游典.*联系",
}


async def stage(db):
    rows = list(await db.scalars(select(Candidate).where(Candidate.tenant_id == TENANT)))
    keys = {row.id for row in rows}
    known = {identity(row.question) for row in rows}
    stats = Counter()
    evidence = {}
    messages = await db.stream(
        select(RawMessage.id, RawMessage.body).where(
            RawMessage.tenant_id == TENANT,
            RawMessage.role.in_(["group_customer", "group_member", "group_peer"]),
        )
    )
    async for ref, body in messages:
        text = clean(body)
        stats["scanned"] += 1
        q = intent(text)
        if q:
            evidence.setdefault(q, []).append(ref)
        for gap, pattern in GAPS.items():
            if re.search(pattern, text, re.I):
                evidence.setdefault(gap, []).append(ref)

    def add(q, a, sources):
        key = hashlib.sha256(f"{TENANT}/ktr-review/v1/{identity(q)}".encode()).hexdigest()
        if key in keys or identity(q) in known:
            stats["existing"] += 1
            return
        if (a and not reusable(q, a)) or redact_pii(q + a).redaction_count:
            raise ValueError(q)
        refs = evidence.get(q, [])
        if refs:
            sources = [*sources, "历史群聊提问", *refs[:10]]
        db.add(
            Candidate(
                id=key,
                tenant_id=TENANT,
                question=q,
                answer=a,
                sources=sources,
                status="pending",
                confidence=0.0 if not a else (0.45 if "实机" in sources[0] else 0.7),
                note="日常咨询 · " + sources[0] + (" · 需核实后补充" if not a else " · 待人工审核"),
            )
        )
        known.add(identity(q))
        stats["drafts" if a else "gaps"] += 1

    for e in ENTRIES.values():
        if e.draft:
            add(e.title, e.draft, [*e.sources, "同义问法 · " + " / ".join(e.variants)])
    for title in GAPS:
        if title in evidence:
            add(title, "", ["历史群聊 · 待补充"])
    return dict(stats)


async def main(apply):
    if __package__:
        from scripts.nap_trial import LAB, make_app
    else:
        from nap_trial import LAB, make_app
    if not (LAB / "trial.db").is_file():
        raise RuntimeError("Trial database missing")
    make_app()
    try:
        async with get_session_factory()() as db:
            stats = await stage(db)
            if apply:
                await db.commit()
            else:
                await db.rollback()
            print("applied" if apply else "preview", stats)
    finally:
        await get_engine().dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    asyncio.run(main(parser.parse_args().apply))

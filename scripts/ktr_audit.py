"""Local audit. Only reads SQLite snapshots. RAG writes go to disposable memory."""

import asyncio
import json
import sqlite3
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from erp_agent.channels.approved_reply import qualified
from erp_agent.channels.smart_friend import route
from erp_agent.core.config import get_settings
from erp_agent.db.base import Base
from erp_agent.learning.faq import identity
from erp_agent.learning.ktr_evidence import assess_all
from erp_agent.learning.rag_store import KnowledgeRAGStore

LAB = Path(__file__).resolve().parents[1] / "data" / "nap-lab"
OUT = LAB / "reanalysis"


def snapshot():
    db = sqlite3.connect((LAB / "trial.db").as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        rows = []
        for row in db.execute(
            "select id,question,answer,note,sources,status from qa_candidates "
            "where tenant_id='nap-trial' and status in ('pending','approved') order by created_at"
        ):
            entry = SimpleNamespace(**dict(row))
            entry.sources = json.loads(entry.sources)
            rows.append(entry)
        published = list(
            db.execute("""select distinct d.title,d.content from knowledge_documents d
            join knowledge_versions v on v.document_id=d.id
            join qa_candidates c on v.candidate_id=c.id
            where d.tenant_id='nap-trial' and d.tenant_id=v.tenant_id and v.tenant_id=c.tenant_id
            and d.is_active and d.source_type='approved' and c.status='approved'
            and c.question=d.title and c.answer=d.content""")
        )
        return rows, published
    finally:
        db.close()


def report(rows):
    evidence = assess_all(rows)
    drafts = [
        r
        for r in rows
        if r.status == "pending" and r.answer.strip() and r.note.startswith("日常咨询")
    ]
    for name, category in [
        ("ktr", "KTPocket 官网"),
        ("android", "Android 通用"),
        ("manual", "单独核实"),
    ]:
        group = [r for r in drafts if evidence[r.id]["group"] == category]
        lines = [
            f"# {category} · {len(group)} 条待审核",
            "",
            "本地快照。请在工作台检查适用范围并决定是否批准。",
            "",
        ]
        for i, r in enumerate(group, 1):
            check = evidence[r.id]
            lines.extend([f"## {i}. {r.question}", "", r.answer, "", check["reason"], ""])
            for link in check["links"]:
                lines.extend([f"[{link}]({link})", ""])
        (OUT / f"m50-{name}.md").write_text("\n".join(lines), encoding="utf8")
        print(category, len(group))
    return (
        [(r.question, r.answer) for r in drafts if evidence[r.id]["links"]],
        [(r.question, r.answer) for r in drafts if not evidence[r.id]["links"]],
    )


class Offline:
    async def complete(self, *args, **kwargs):
        return None


async def replay(published, checked, drafts, samples):
    if get_settings().embedding_provider != "deterministic":
        raise ValueError("Replay requires a local deterministic encoder")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    results = []
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as db:
            rag = KnowledgeRAGStore(db)
            docs = {}
            for label, items in [
                ("正式库", published),
                ("模拟加入官方依据组", checked),
                ("模拟加入全部草稿", drafts),
            ]:
                for title, answer in items:
                    doc = await rag.upsert_document(
                        "offline",
                        title=title,
                        content=answer,
                        category="reviewed",
                        auto_commit=False,
                    )
                    if qualified(doc):
                        docs[doc.id] = {"question": title, "answer": answer}
                await db.commit()
                for cohort, query, target in samples:
                    hits = await rag.search("offline", query, top_k=1)
                    top = hits[0] if hits else None
                    key, reason, _ = await route(db, query, docs, Offline())
                    match = bool(target and top and identity(top.title) == identity(target))
                    results.append(
                        dict(
                            cohort=cohort,
                            label=label,
                            query=query,
                            target=target,
                            retrieved=top.title if top else "",
                            score=top.score if top else 0,
                            correct=match,
                            preview=top.content if match else "",
                            answer=docs[key]["answer"] if key else "",
                            reason=reason,
                        )
                    )
        return results
    finally:
        await engine.dispose()


async def main():
    get_settings().embedding_provider = "deterministic"
    OUT.mkdir(exist_ok=True)
    rows, published = snapshot()
    checked, drafts = report(rows)
    path = OUT / "m50-sample.json"
    if not path.exists():
        return
    samples = json.loads(path.read_text(encoding="utf8"))
    print("published", len(published), "samples", len(samples))
    results = await replay(published, checked, drafts, samples)
    lines = [
        "# 本地脱敏回放",
        "",
        "按事先标注的目标问题评估。首位相关仅表示话题一致。无在线模型复核，不发送、不建人工工单。",
        "",
    ]
    for cohort, label in dict.fromkeys((r["cohort"], r["label"]) for r in results):
        group = [r for r in results if (r["cohort"], r["label"]) == (cohort, label)]
        print(
            cohort,
            label,
            len(group),
            Counter(
                "相关" if r["correct"] else "未命中" if r["target"] else "无对应" for r in group
            ),
            "local replies",
            sum(bool(r["answer"]) for r in group),
        )
        lines.extend([f"## {cohort} · {label}", ""])
        for r in group:
            lines.extend(
                [
                    f"### {r['query']}",
                    "",
                    f"目标问题　{r['target'] or '无对应答案'}",
                    "",
                    f"首位　{r['retrieved'] or '无'}（{r['score']}）",
                    "",
                    "相关草稿预览　" + (r["preview"] or "无"),
                    "",
                    "离线路由　" + (r["answer"] or r["reason"]),
                    "",
                ]
            )
            if r["correct"] or r["answer"]:
                print(r["target"], r["score"], bool(r["answer"]))
    (OUT / "m50-replay.md").write_text("\n".join(lines), encoding="utf8")


if __name__ == "__main__":
    asyncio.run(main())

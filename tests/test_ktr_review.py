from datetime import timedelta
from unittest.mock import AsyncMock

from scripts.ktr_review import TENANT, stage
from sqlalchemy import select

from erp_agent.api.v1.reviews import Decision, decide
from erp_agent.channels.approved_reply import plan
from erp_agent.channels.smart_friend import catalog, route
from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, RawMessage
from erp_agent.learning.faq import ENTRIES, identity, intent
from erp_agent.learning.pipeline import LearningBatchReport, SelfLearningPipeline
from erp_agent.learning.rag_store import KnowledgeRAGStore


def test_aliases():
    assert len({identity(q) for q in ENTRIES}) > 200
    for e in ENTRIES.values():
        for alias in e.variants:
            assert intent("您好，请问" + alias + "呀？") == e.title
    for sample, expected in [
        ("请问，KT-R1 支持 TF卡吗呀？", "KTR1 能插 TF 卡吗？"),
        ("KTPocket R2 的电池容量是多少呢", "KTR2 两种屏幕版本电池容量一样吗？"),
        ("您好，ＫＴＲ２有哪几种存储组合？", "KTR2 有哪些内存和存储配置？"),
    ]:
        assert intent(sample) == expected
    for q in (
        "KTR3支持多少瓦快充？",
        "KTR2什么时候发货？",
        "KTR1不能插TF卡吗",
        "KTR2电池多大，多少钱",
        "KTR1 Pro能插TF卡吗",
    ):
        assert not intent(q)


async def test_preview_and_approval(db_session):
    db = db_session
    for i, role in enumerate(["group_peer", "customer"]):
        db.add(
            RawMessage(
                id=str(i),
                tenant_id=TENANT,
                conversation_key="room",
                sender_key="sample",
                role=role,
                body="KOS 可以跨平台同步存档吗",
                sent_at=utcnow(),
                expires_at=utcnow() + timedelta(hours=1),
            )
        )
    await db.commit()
    stats = await stage(db)
    assert stats["drafts"] >= 170 and stats["gaps"] == stats["scanned"] == 1
    await db.commit()
    rows = list(await db.scalars(select(Candidate)))
    assert all(r.status == "pending" for r in rows)
    gap = next(r for r in rows if not r.answer)
    assert "0" in gap.sources and "1" not in gap.sources
    row = next(r for r in rows if r.question == "KTR1 用的哪款 GPU？")
    sample = "请问 KT-R1 显卡是啥呀？"
    store = KnowledgeRAGStore(db)
    assert not await store.search(TENANT, sample)
    assert not await catalog(db)
    gap.answer = "人工草稿"
    await db.commit()
    assert (await stage(db))["existing"] == len(rows)
    assert gap.answer == "人工草稿"
    await decide(db, TENANT, row.id, Decision(action="approve"))
    await db.commit()
    assert (await plan(db, TENANT, sample)).decision == "match"
    assert (await plan(db, TENANT, sample + "价格多少")).decision == "human"
    hits = await store.search(TENANT, sample)
    assert len(hits) == 1 and hits[0].score == 1 and hits[0].content == row.answer
    assert not await store.search("other", sample)
    assert not await store.search(TENANT, sample, category="unrelated")
    docs = await catalog(db)
    model = AsyncMock()
    assert (await route(db, sample, docs, model))[0] in docs
    assert not (await route(db, sample.replace("R1", "R3"), docs, model))[0]
    docs["conflict"] = {"question": sample, "answer": "冲突"}
    assert not (await route(db, sample, docs, model))[0]
    model.complete.assert_not_called()


async def test_learning_merges_only_same_answers(db_session):
    flow = SelfLearningPipeline(db_session)
    a = "KTR1 掌机配有 TF 卡槽，可以扩展文件存储。"
    for i, (q, answer) in enumerate(
        [
            ("KTR1 支持 TF 卡吗？", a),
            ("KTR1 能插 TF 卡吗？", a),
            ("KTR1 支持 TF 卡吗？", "不同版本的掌机扩展能力还需确认。"),
        ]
    ):
        await flow.candidate(
            LearningBatchReport("local"), q, answer, [str(i)], 0.6, local_only=True
        )
    await db_session.commit()
    rows = list(await db_session.scalars(select(Candidate)))
    assert len(rows) == 2 and any(r.sources == ["0", "1"] for r in rows)

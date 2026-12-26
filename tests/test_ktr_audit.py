from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from scripts.ktr_audit import replay
from sqlalchemy import select

from erp_agent.api.v1.reviews import Batch, batch, queue
from erp_agent.db.models import Candidate, KnowledgeVersion
from erp_agent.learning.faq import ENTRIES
from erp_agent.learning.ktr_evidence import CHECKED, assess


def test_exact_revision():
    assert len(CHECKED) == 110
    assert set(CHECKED) <= ENTRIES.keys()
    for title, entry in ENTRIES.items():
        if not entry.draft:
            continue
        row = SimpleNamespace(
            question=title, answer=entry.draft, note="日常咨询", sources=list(entry.sources)
        )
        assert bool(assess(row)["links"]) == (title in CHECKED)
        row.answer += "变动"
        assert not assess(row)["links"]


async def test_scope_and_revision(db_session):
    db = db_session
    tenant = "audit"
    entries = [ENTRIES[t] for t in list(CHECKED)[:2]] + [ENTRIES["KTR 摇杆不碰也自己移动怎么办？"]]
    for i, e in enumerate(entries):
        db.add(
            Candidate(
                id=str(i),
                tenant_id=tenant,
                question=e.title,
                answer=e.draft,
                confidence=0.5,
                note="日常咨询",
                sources=[],
            )
        )
    await db.commit()
    revisions = {r["id"]: r["updated_at"] for r in await queue(tenant, db)}
    good = {k: revisions[k] for k in ("0", "1")}
    for rev, org, group in [
        (revisions, tenant, "KTPocket 官网"),
        (good, "other", "KTPocket 官网"),
        (good, tenant, "Android 通用"),
        ({**good, "1": "old"}, tenant, "KTPocket 官网"),
    ]:
        with pytest.raises(HTTPException) as exc:
            await batch(Batch(group=group, revisions=rev), org, db)
        assert exc.value.status_code == 409
        assert not await db.scalar(select(KnowledgeVersion))
    request = Batch(group="KTPocket 官网", revisions=good)
    assert await batch(request, tenant, db) == {"reviewed": 2}
    assert len(await queue(tenant, db)) == 1
    with pytest.raises(HTTPException):
        await batch(request, tenant, db)
    assert len(list(await db.scalars(select(KnowledgeVersion)))) == 2


async def test_offline_replay(db_session, monkeypatch):
    from erp_agent.core.config import get_settings

    monkeypatch.setattr(get_settings(), "embedding_provider", "deterministic")
    item = ENTRIES["KTR1 用的哪款 GPU？"]
    results = await replay(
        [], [(item.title, item.draft)], [], [("synthetic", item.variants[0], item.title)]
    )
    assert [r["correct"] for r in results] == [False, True, True]
    assert not await db_session.scalar(select(Candidate))


def test_unrelated_conflicts_stay_out_of_daily_counts():
    from erp_agent.learning.ktr_evidence import assess_all

    rows = [
        SimpleNamespace(id=i, question="同题", answer="有答案", note=note)
        for i, note in enumerate(["历史", "日常咨询"])
    ]
    checks = assess_all(rows)
    assert checks[0]["group"] == "其他待审"
    assert checks[1]["group"] == "单独核实"

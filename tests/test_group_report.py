from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException

from erp_agent.api.v1.group_report import report
from erp_agent.db.models import Candidate, GroupInsight
from erp_agent.learning.group_triage import grounded


def test_no_guessed_models():
    assert grounded("Q", "还有 KTR", "KT-R1有货吗？") == ("X", "")
    assert grounded("Q", "固件升级要备份么", "KT-R1升级要备份吗？") == ("Q", "固件升级要备份么")
    assert grounded("Q", "KT-R3金属版后壳变了么", "KT-R3塑料版变了么")[1] == "KT-R3金属版后壳变了么"


async def test_report(db_session):
    db = db_session
    tenant = "nap-trial"
    dt = datetime(2026, 1, 1, 16, 1, tzinfo=UTC)

    def insight(key, kind, **kw):
        return GroupInsight(
            id=key,
            kind=kind,
            tenant_id=tenant,
            conversation_key="local",
            sender_key="local",
            sent_at=dt,
            product="KT-R3",
            category="外观结构",
            summary="后壳怎么调整？",
            source="群管理",
            **kw,
        )

    db.add(insight("q", "Q"))
    await db.commit()
    day = date(2026, 1, 2)
    assert (await report(day, tenant, db))["open_count"] == 1
    assert (await report(date(2026, 1, 1), tenant, db))["total"] == 0
    linked = Candidate(
        id="c",
        tenant_id=tenant,
        question="后壳怎么调整？",
        answer="后壳不建议自行拆开调整。",
        confidence=0.75,
        sources=[],
    )
    db.add_all([linked, insight("a", "A", candidate_id="c", question_id="q")])
    await db.commit()
    data = await report(day, tenant, db)
    assert data["reviews"] == {"pending": 1} and data["open_count"] == 0
    assert data["threads"][0]["answers"][0]["source"] == "群管理"
    assert "sender_key" not in str(data)
    linked.status = "rejected"
    await db.commit()
    assert (await report(day, tenant, db))["open_count"] == 1
    with pytest.raises(HTTPException):
        await report(day, "other", db)

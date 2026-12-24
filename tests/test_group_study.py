import json
from datetime import timedelta

from sqlalchemy import select

from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, GroupInsight, KnowledgeDocument, RawMessage
from erp_agent.learning.group_study import import_legacy, study


def row(i, text, role="group_peer", group="test", quote=None):
    return RawMessage(
        id=str(i),
        body=text,
        tenant_id="nap-trial",
        conversation_key=group,
        role=role,
        quote_key=quote,
        sender_key=str(i),
        mentions=[],
        sent_at=utcnow() + timedelta(seconds=i),
        expires_at=utcnow() + timedelta(days=1),
    )


class Provider:
    async def complete(self, tenant, client, purpose, guide, prompt):
        data = json.loads(prompt)
        assert "private" not in prompt and "13800138000" not in prompt
        return json.dumps(
            [["Q" if "么" in s else "A", "KT-R3", "外观结构", s, 1] for s in data["messages"]]
        )


def settings():
    return get_settings().model_copy(
        update=dict(default_tenant_id="nap-trial", trial_doubao=True, trial_group_analysis=True)
    )


async def test_thread(db_session):
    db = db_session
    cfg = settings()
    db.add_all(
        [row(1, "金属版后壳天线会调整么", "peer_answer"), row(2, "private", "customer", "other")]
    )
    await db.commit()
    assert await import_legacy(db) == 1
    assert await study(db, cfg, Provider()) == 1
    assert (await db.get(GroupInsight, "1")).kind == "Q"
    assert not await db.scalar(select(Candidate))
    db.add_all(
        [
            row(3, "金属版后壳的天线位置目前没有调整。", quote="1"),
            row(4, "后壳天线仍然在原来的位置。", "group_admin", quote="1"),
            row(5, "听说后壳天线稍后可能发生变化。", quote="1"),
            row(6, "后壳天线的位置后续请以公告为准。", "group_staff", quote="1"),
            row(7, "后壳天线仍在左侧，电话13800138000", quote="unknown"),
        ]
    )
    await db.commit()
    assert await study(db, cfg, Provider()) == 5
    items = (await db.scalars(select(Candidate))).all()
    assert sorted(r.confidence for r in items) == [0.55, 0.75, 0.95]
    assert all(r.status == "pending" for r in items)
    assert (await db.get(GroupInsight, "5")).kind == "R"
    assert not (await db.get(GroupInsight, "7")).candidate_id
    assert not await db.get(GroupInsight, "2")
    items[0].status = "rejected"
    await db.commit()
    assert await study(db, cfg, Provider()) == 0
    assert items[0].status == "rejected"
    assert not await db.scalar(select(KnowledgeDocument))


async def test_separation(db_session):
    db = db_session
    db.add_all(
        [
            row(1, "固件需要升级么"),
            row(2, "固件可以从系统设置检查更新", "group_peer", "other", "1"),
            row(3, "请处理订单和投诉"),
        ]
    )
    await db.commit()
    assert await study(db, settings(), Provider()) == 2
    assert await study(db, settings(), Provider()) == 1
    assert not await db.scalar(select(Candidate))
    assert (await db.get(GroupInsight, "3")).kind == "blocked"

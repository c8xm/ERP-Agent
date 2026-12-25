import json
from datetime import timedelta

from sqlalchemy import select

from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import (
    Candidate,
    GroupInsight,
    KnowledgeDocument,
    RawMessage,
    ReplyDraft,
    ThreadCheck,
)
from erp_agent.learning.thread_worker import review_once


def add(db, n, text, kind="X", group="g"):
    attrs = dict(
        id=str(n),
        sender_key=str(n),
        tenant_id="nap-trial",
        sent_at=utcnow() + timedelta(seconds=n),
        conversation_key=group,
    )
    db.add(
        RawMessage(**attrs, body=text, role="group_peer", expires_at=utcnow() + timedelta(days=1))
    )
    db.add(
        GroupInsight(
            **attrs, kind=kind, product="未知", summary="", source="群友经验", category="配置性能"
        )
    )


def settings():
    return get_settings().model_copy(
        update=dict(default_tenant_id="nap-trial", trial_doubao=True, trial_group_analysis=True)
    )


class Model:
    calls = 0

    async def complete(self, tenant, client, purpose, system, prompt):
        self.calls += 1
        assert purpose == "thread_review" and "13800138000" not in prompt
        assert len(json.loads(prompt)["lines"]) == 2
        return json.dumps([[1, [2], "掌机屏幕尺寸?", "屏幕为6寸"]])


async def test_incremental(db_session):
    db = db_session
    model = Model()
    cfg = settings()
    add(db, 1, "掌机屏幕多大? 电话13800138000", "Q")
    await db.commit()
    assert await review_once(db, cfg, model) == 0
    add(db, 2, "6寸的")
    await db.commit()
    assert await review_once(db, cfg, model) == 1
    assert await review_once(db, cfg, model) == 0
    assert model.calls == 1
    item = await db.scalar(select(Candidate))
    assert item.status == "pending" and "6寸的" in item.answer
    assert not await db.scalar(select(KnowledgeDocument))
    assert not await db.scalar(select(ReplyDraft))


async def test_retry_and_no_mismatch(db_session):
    db = db_session
    cfg = settings()
    add(db, 1, "掌机屏幕多大?", "Q")
    add(db, 2, "聊其他话题")
    add(db, 3, "6寸的", group="other")
    await db.commit()

    class Failure:
        async def complete(self, *args):
            return None

    assert await review_once(db, cfg, Failure()) == 0
    assert not await db.scalar(select(ThreadCheck))
    assert await review_once(db, cfg, Model()) == 0
    assert not await db.scalar(select(Candidate))
    assert not await db.get(ThreadCheck, "3")

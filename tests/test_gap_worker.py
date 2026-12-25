import json
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from erp_agent.api.v1.product_gaps import Edit, gaps, save_edit
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import (
    Candidate,
    GapContext,
    GapProgress,
    GroupInsight,
    KnowledgeDocument,
    ProductCheck,
    RawMessage,
    ReplyDraft,
)
from erp_agent.learning.gap_worker import TENANT, tick


def cfg():
    return get_settings().model_copy(
        update=dict(default_tenant_id=TENANT, trial_doubao=True, trial_group_analysis=True)
    )


class Provider:
    def __init__(self, response):
        self.response = response
        self.calls = 0

    async def complete(self, tenant, client, purpose, system, payload):
        assert tenant == TENANT and purpose == "thread_review"
        assert "13800138000" not in payload and "跨群" not in payload
        self.calls += 1
        return json.dumps(self.response) if self.response is not None else None


async def add(
    db, key, text, kind="A", group="group", role="group_peer", delay=0, quote=None, sender=None
):
    values = dict(
        id=key,
        tenant_id=TENANT,
        conversation_key=group,
        sender_key=sender or key,
        sent_at=utcnow() + timedelta(seconds=delay),
    )
    db.add(
        RawMessage(
            **values, body=text, role=role, quote_key=quote, expires_at=utcnow() + timedelta(days=1)
        )
    )
    if role == "group_peer":
        db.add(
            GroupInsight(
                **values,
                kind=kind,
                product="未知",
                summary="",
                source="群友经验",
                category="配置性能",
            )
        )
    if kind == "Q":
        db.add(
            ProductCheck(
                id=key,
                tenant_id=TENANT,
                question=text,
                product="KTR2",
                origin="群聊" if role == "group_peer" else "私聊",
                sent_at=values["sent_at"],
            )
        )
    await db.commit()


async def test_resume_after_expiry(db_session):
    db = db_session
    await add(db, "q", "KTR2屏幕尺寸?", "Q")
    model = Provider(["KTR2", [1], "", []])
    assert await tick(db, cfg(), model) == 1
    assert await tick(db, cfg(), model) == 0 and model.calls == 1
    db.expire_all()
    draft = await db.get(GapContext, "q")
    assert draft.model_name == "KTR2" and not draft.answer
    await db.delete(await db.get(RawMessage, "q"))
    await add(db, "x", "跨群", group="another")
    await add(db, "noise", "KTR3屏幕是8寸", delay=2000)
    assert await tick(db, cfg(), model) == 1 and model.calls == 1
    await add(db, "a", "KTR2屏幕为6寸，电话13800138000", delay=3600)
    model.response = ["KTR3", [2], "模型乱猜9寸", [2]]
    await tick(db, cfg(), model)
    assert draft.model_name == "KTR2" and "6寸" in draft.answer and "9寸" not in draft.answer
    assert await tick(db, cfg(), model) == 0 and model.calls == 2
    for t in (Candidate, ReplyDraft, KnowledgeDocument):
        assert not await db.scalar(select(t))


async def test_old_preview_and_edit(db_session):
    db = db_session
    await add(db, "q", "KTR2屏幕尺寸?", "Q")
    db.add(
        GapContext(id="q", tenant_id=TENANT, model_name="KTR2", answer="", note="保留", evidence=[])
    )
    await db.commit()
    model = Provider(["", [], "", []])
    assert await tick(db, cfg(), model) == 0 and model.calls == 0
    assert await db.get(GapProgress, "q")
    edit = Edit(question="KTR2屏幕尺寸是多少?", answer="人工修订")
    await save_edit("q", edit, TENANT, db)
    with pytest.raises(HTTPException):
        await save_edit("q", edit, TENANT, db)
    await add(db, "q2", "ktr2 屏幕尺寸？", "Q")
    await add(db, "a", "屏幕为6寸", quote="q")
    assert await tick(db, cfg(), model) == 0 and not model.calls
    (item,) = await gaps(db, TENANT)
    assert item["revision"] == 1 and item["context"]["answer"] == "人工修订" and item["count"] == 2
    assert not await db.get(GapContext, "q2")
    await save_edit("q", Edit(question=edit.question, answer="改过", revision=1), TENANT, db)
    assert (await gaps(db, TENANT))[0]["revision"] == 2


async def test_repeated_question_has_one_draft_and_separate_evidence(db_session):
    db = db_session
    await add(db, "old", "KTR2屏幕多大?", "Q")
    model = Provider(["KTR2", [1], "", []])
    await tick(db, cfg(), model)
    await add(db, "next", "KTR2屏幕多大？", "Q", group="second")
    await tick(db, cfg(), model)
    assert model.calls == 1
    model.response = ["", [], "6寸", [2]]
    await add(db, "answer", "屏幕为6寸", group="second", quote="next")
    await tick(db, cfg(), model)
    assert model.calls == 2
    (item,) = await gaps(db, TENANT)
    assert "6寸" in item["context"]["answer"]
    assert item["count"] == 2 and not await db.get(GapContext, "next")


async def test_customer_identifies_device_first(db_session):
    db = db_session
    await add(db, "before", "用的是 KT-R2", role="customer", sender="same", delay=-30)
    await add(db, "q", "充电时黑屏怎么办?", "Q", role="customer", sender="same")
    model = Provider(["KTR2", [1], "", []])
    assert await tick(db, cfg(), model) == 1
    assert (await db.get(GapContext, "q")).model_name == "KTR2"


async def test_retry_private(db_session):
    db = db_session
    await add(db, "q", "掌机屏幕多大?", "Q", role="customer", sender="peer")
    model = Provider(None)
    assert await tick(db, cfg(), model) == 0
    state = await db.get(GapProgress, "q")
    assert state.retry_at
    state.retry_at = None
    await add(db, "follow", "我的机型是KTR2", role="customer", sender="peer")
    model.response = ["KTR2", [2], "猜的", [2]]
    assert await tick(db, cfg(), model) == 1
    d = await db.get(GapContext, "q")
    assert d.model_name == "KTR2" and not d.answer
    await add(db, "reply", "屏幕为6寸", role="staff", quote="q", delay=3600)
    model.response = ["", [], "6寸", [2]]
    await tick(db, cfg(), model)
    assert "6寸" in d.answer

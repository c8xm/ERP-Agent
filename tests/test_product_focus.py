import json
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from erp_agent.api.v1.product_gaps import Supplement, gaps, submit
from erp_agent.api.v1.reviews import Decision, decide
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, KnowledgeDocument, ProductCheck, RawMessage, ReplyDraft
from erp_agent.learning.product_focus import TENANT, eligible_pair, relevant, scan


def test_relevance():
    from erp_agent.learning.group_triage import product

    assert product("KTR2", "其他") == "KT-R2"
    assert not relevant("汽车漂移怎么操作")
    assert not relevant("KPA掌机兼容性")
    assert relevant("KTPocket 怎么更新固件？") and relevant("KTR2支持什么接口")
    assert not relevant("还有 KTR 吗？")
    assert not relevant("Switch 屏幕怎么样？")
    assert not eligible_pair("掌机怎么充电", "可能用这个接口")
    assert not eligible_pair("烧录卡可以用吗", "能")


async def test_scoped_scan(db_session):
    db = db_session
    cfg = get_settings().model_copy(
        update=dict(default_tenant_id=TENANT, trial_doubao=True, trial_group_analysis=True)
    )

    class Model:
        async def complete(self, tenant, client, purpose, system, prompt):
            assert purpose == "thread_review" and "13800138000" not in prompt
            assert len(json.loads(prompt)["lines"]) == 1
            return '[[1,"KTR3 屏幕黑屏怎么办?"]]'

    for n, tenant in enumerate([TENANT, "other"]):
        db.add(
            RawMessage(
                id=str(n),
                tenant_id=tenant,
                conversation_key="anon",
                sender_key="a",
                role="customer",
                body="KTR2 屏幕黑屏怎么办? 电话13800138000",
                sent_at=utcnow(),
                expires_at=utcnow() + timedelta(hours=1),
            )
        )
    await db.commit()
    assert await scan(db, cfg, Model()) == 1
    assert await scan(db, cfg, Model()) == 0
    (item,) = await gaps(db, TENANT)
    assert item["product"] == "KTR2" and "KTR3" not in item["question"]
    assert "13800138000" not in str(item)


async def test_supplement_pending(db_session):
    db = db_session
    for n, q in enumerate(["掌机黑屏怎么办", "KTR2屏幕闪烁怎么办", "KTR2屏幕闪烁怎么办?"]):
        db.add(
            ProductCheck(
                id=str(n),
                tenant_id=TENANT,
                origin="群聊",
                sent_at=utcnow(),
                question=q,
                product="KTR2" if n else "机型待确认",
            )
        )
    db.add(
        Candidate(
            id="weak",
            tenant_id=TENANT,
            question="原问题",
            answer="猜测",
            sources=["1"],
            confidence=0.55,
        )
    )
    await db.commit()
    with pytest.raises(HTTPException):
        await gaps(db, "wrong")
    item, other = await gaps(db, TENANT)
    assert item["weak"] and item["count"] == 2 and other["product"] == "机型待确认"
    key = item["id"]
    with pytest.raises(HTTPException):
        await submit(key, Supplement(question=item["question"], answer="查看订单号"), TENANT, db)
    body = Supplement(question=item["question"], answer="先确认屏幕设置和固件版本。")
    result = await submit(key, body, TENANT, db)
    assert result["status"] == "pending" and len(await gaps(db, TENANT)) == 1
    with pytest.raises(HTTPException):
        await submit(key, body, TENANT, db)
    await decide(db, TENANT, result["id"], Decision(action="reject"))
    await db.commit()
    assert len(await gaps(db, TENANT)) == 2
    second = (await submit(key, body, TENANT, db))["id"]
    assert second != result["id"]
    assert not await db.scalar(select(KnowledgeDocument))
    assert not await db.scalar(select(ReplyDraft))
    await decide(db, TENANT, second, Decision(action="approve"))
    await db.commit()
    assert await db.scalar(select(KnowledgeDocument))
    assert len(await gaps(db, TENANT)) == 1
    assert not await db.scalar(select(ReplyDraft))

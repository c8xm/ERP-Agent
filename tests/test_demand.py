import json
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from erp_agent.api.v1.product_gaps import Edit, Supplement, demands, save_edit, submit
from erp_agent.api.v1.reviews import Decision, decide
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, DemandCheck, KnowledgeDocument, RawMessage, ReplyDraft
from erp_agent.learning.demand import TENANT, decode, extract
from erp_agent.learning.demand_board import relevance
from erp_agent.learning.demand_topics import assign, cluster


def settings():
    return get_settings().model_copy(
        update=dict(default_tenant_id=TENANT, trial_doubao=True, trial_group_analysis=True)
    )


def message(key, speaker, text, seconds=0, group="g"):
    return RawMessage(
        id=key,
        tenant_id=TENANT,
        conversation_key=group,
        sender_key=speaker,
        body=text,
        role="group_peer",
        sent_at=utcnow() + timedelta(seconds=seconds),
        expires_at=utcnow() + timedelta(hours=1),
    )


class Model:
    calls = 0

    async def complete(self, tenant, client, purpose, system, payload):
        self.calls += 1
        assert "13800138000" not in payload and "person_" not in payload
        if client == "demand-topics":
            return "[[1,2]]"
        return json.dumps(
            [
                [[1, 3], 3, "建议增加掌机电池检测功能"],
                [[2], 3, "希望掌机能检测电池"],
                [[4], 2, "KTR2黑屏怎么办"],
            ]
        )


async def test_complete_workflow(db_session):
    db = db_session
    db.add_all(
        [
            message("a", "person_1", "建议增加", 0),
            message("b", "person_2", "希望掌机能检测电池", 1),
            message("c", "person_1", "掌机电池检测功能 13800138000", 2),
            message("d", "person_3", "KTR2黑屏怎么办", 3),
        ]
    )
    await db.commit()
    now = utcnow()
    model = Model()
    assert await extract(db, settings(), model, until=now) == 4
    assert await extract(db, settings(), model, until=now) == 0
    assert await cluster(db, settings(), model) == 3
    assert await cluster(db, settings(), model) == 0 and model.calls == 2
    top, other = await demands(TENANT, db)
    assert top["count"] == 2 and top["fragments"] == 3 and len(top["variants"]) == 2
    assert other["category"] == "故障反馈" and other["level"] == 3
    assert "person_" not in str(top)
    assert not await db.scalar(select(Candidate))
    with pytest.raises(HTTPException):
        await demands("wrong", db)
    key = top["id"]
    await save_edit(key, Edit(question="掌机的电池检测功能", answer="核对中"), TENANT, db)
    assert (await demands(TENANT, db))[0]["revision"] == 1
    result = await submit(
        key,
        Supplement(
            question="掌机如何检测电池",
            answer="请提供掌机型号及当前系统版本以核对适用方法。",
            revision=1,
        ),
        TENANT,
        db,
    )
    assert result["status"] == "pending"
    assert (await demands(TENANT, db))[0]["status"] == "待审核"
    await decide(db, TENANT, result["id"], Decision(action="reject"))
    await db.commit()
    assert (await demands(TENANT, db))[0]["status"] == "待补充"
    assert not await db.scalar(select(KnowledgeDocument))
    assert not await db.scalar(select(ReplyDraft))


@pytest.mark.parametrize(
    ("who", "when", "where"), [("b", 1, "g"), ("a", 130, "g"), ("a", 2, "other")]
)
def test_boundaries(who, when, where):
    rows = [(message("1", "a", "掌机"), None), (message("2", who, "开不了机", when, where), None)]
    assert not decode('[[[1,2],2,"掌机开不了机"]]', rows, {"1", "2"})
    assert not decode('[[[2],2,"KTR3开不了机"]]', rows, {"2"})


def test_merge_constraints():
    rows = [
        DemandCheck(id=str(i), title=q, product=p, category=c, topic="")
        for i, (q, p, c) in enumerate(
            [
                ("KTR2屏幕", "KTR2", "产品咨询"),
                ("KTR3屏幕", "KTR3", "产品咨询"),
                ("KTR2屏幕故障", "KTR2", "故障反馈"),
                ("KTR2金属版屏幕", "KTR2", "产品咨询"),
            ]
        )
    ]
    assign(rows, "[[1,2],[1,3],[1,4],[1,55]]")
    assert all(not r.topic for r in rows)


def test_different_testing_goals():
    rows = [
        DemandCheck(id=str(i), title=q, product="机型待确认", category="产品咨询", topic="")
        for i, q in enumerate(
            ["存储部件如何判断新旧", "存储是否翻新", "存储寿命怎么测", "存储如何检测"]
        )
    ]
    assign(rows, "[[1,3],[2,4],[1,2]]")
    assert rows[0].topic == rows[1].topic == "0" and not rows[2].topic and not rows[3].topic


async def test_negative_purchase_not_counted(db_session):
    for key, question in [("yes", "想买掌机"), ("no", "不会再购买掌机")]:
        db_session.add(
            DemandCheck(
                id=key,
                topic=key,
                fragments=[key],
                title=question,
                category="购买需求",
                product="机型待确认",
                origin="群聊",
                tenant_id=TENANT,
                sent_at=utcnow(),
            )
        )
    await db_session.commit()
    assert [r["id"] for r in await demands(TENANT, db_session)] == ["yes"]
    assert (
        relevance("Nova内存扩容", "") < relevance("掌机内存扩容", "") < relevance("KTR内存扩容", "")
    )

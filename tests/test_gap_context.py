from datetime import timedelta

import pytest
from sqlalchemy import select

from erp_agent.api.v1.product_gaps import gaps
from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, KnowledgeDocument, ProductCheck, RawMessage, ReplyDraft
from erp_agent.learning.gap_context import build, save_plans
from erp_agent.learning.group_triage import TENANT


def sample():
    rows = [
        (
            RawMessage(
                id=str(i),
                tenant_id=TENANT,
                conversation_key="group",
                role="group_peer",
                sender_key=str(i),
                body=text,
                sent_at=utcnow() + timedelta(seconds=i),
            ),
            None,
        )
        for i, text in enumerate(["KT-R2 屏幕尺寸是多少?", "我的屏幕是6寸"])
    ]
    entry = dict(
        product="KTR2",
        model_lines=[1],
        answer="群友测量为6寸",
        answer_lines=[2],
        note="请核实屏幕参数",
    )
    return rows, entry


@pytest.mark.parametrize(
    "field,value",
    [
        ("product", "KTR3"),
        ("answer", "7寸"),
        ("answer_lines", []),
        ("answer_lines", [1]),
        ("model_lines", [0]),
    ],
)
def test_invalid_evidence(field, value):
    rows, e = sample()
    e[field] = value
    with pytest.raises(ValueError):
        build("0", rows, 1, e)


@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant_id", "other"),
        ("sender_key", "0"),
        ("conversation_key", "other"),
        ("quote_key", "unknown"),
        ("role", "customer"),
    ],
)
def test_wrong_conversation(field, value):
    rows, e = sample()
    setattr(rows[1][0], field, value)
    with pytest.raises(ValueError):
        build("0", rows, 1, e)


async def test_preview_only(db_session):
    rows, e = sample()
    db = db_session
    db.add(
        ProductCheck(
            id="0",
            tenant_id=TENANT,
            question="KTR2屏幕尺寸是多少?",
            origin="群聊",
            product="KTR2",
            sent_at=utcnow(),
        )
    )
    await db.commit()
    for _ in range(2):
        await save_plans(db, [("0", rows, 1, e)])
    (item,) = await gaps(db, TENANT)
    assert item["context"]["model"] == "KTR2"
    assert len(item["context"]["evidence"]) == 2
    assert item["context"]["answer"] == e["answer"]
    for t in (Candidate, ReplyDraft, KnowledgeDocument):
        assert not await db.scalar(select(t))

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from erp_agent.api.v1.reviews import Decision, decide
from erp_agent.channels.nap_lab import Scope
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, ConversationTurn, Feedback, KnowledgeDocument, ReplyDraft
from erp_agent.learning.fault_cases import LOCK, TAG, build, review, suggestion, trace
from erp_agent.learning.fault_worker import scan

FIX = "请在掌机系统设置中重新校准摇杆后再试。"


def series(lines):
    now = utcnow() - timedelta(days=2)
    return list(
        build(
            [
                r
                for i, (text, staff) in enumerate(lines)
                if (r := trace(get_settings(), "example", now + timedelta(seconds=i), text, staff))
            ]
        )
    )


@pytest.mark.parametrize(
    ("feedback", "pick", "answer"),
    [
        ("谢谢", "1", ""),
        ("已经解决了", "0", ""),
        ("现在正常了", "1", FIX),
        ("还是不行", "1", ""),
        ("没有解决", "2", ""),
        ("会不会没用？", "1", ""),
        ("已经解决了", "1。", ""),
        ("已经解决了", None, ""),
        ("已解决，又黑屏了", "1", ""),
    ],
)
async def test_operator_evidence(db_session, feedback, pick, answer):
    (case,) = series([("KTR1摇杆漂移", False), (FIX, True), (feedback, False)])
    model = AsyncMock()
    model.complete.return_value = pick
    await review(db_session, model, case)
    row = (await db_session.scalars(select(Candidate))).one()
    assert row.answer == answer and row.status == "pending"
    assert not await db_session.scalar(select(KnowledgeDocument))


def test_no_wrong_attribution():
    assert not suggestion("请重启，手机号13800000000")
    assert not suggestion("您好，我是 KTR 客服助手。请重启设备。")
    first, second = series(
        [("KTR1摇杆漂移", False), (FIX, True), ("KTPocket黑屏", False), ("已经好了", False)]
    )
    assert not first["feedback"] and not second["operator"]
    (case,) = series(
        [("KTR1", False), ("开机后黑屏", False), ("已重启", False), ("还是不行，怎么办？", False)]
    )
    assert case["action"] == "重启" and case["feedback"] == "无效"


async def test_replay(db_session, monkeypatch):
    db = db_session
    cfg = get_settings()
    for k, v in dict(
        trial_doubao=True, learning_enabled=True, default_tenant_id="nap-trial"
    ).items():
        monkeypatch.setattr(cfg, k, v)
    scope = Scope("100001", "all")
    model = AsyncMock()
    now = utcnow() - timedelta(hours=3)

    async def add(text, i, peer="200002"):
        turn = ConversationTurn(
            tenant_id="nap-trial",
            platform="qq",
            conversation_id="lab-100001-private:" + peer,
            external_user_id=peer,
            user_message=text,
            created_at=now + timedelta(minutes=i),
            metadata_json={"context_start": 1},
        )
        db.add(turn)
        await db.commit()
        return turn

    await add("掌机黑屏怎么办？", 0)
    await add("我的掌机是KTR1", 1)
    await add("我已经重启过了", 2)
    last = await add("还是不行，怎么办？", 3)
    model.complete.return_value = "2"
    assert (await scan(db, cfg, scope, model=model))["incomplete"] == 1
    row = (await db.scalars(select(Candidate))).one()
    assert not row.answer and "重启" in row.note and "无效" in row.note
    assert TAG in row.sources and "测试会话" in row.sources and "KTR1" in row.question
    assert (await scan(db, cfg, scope, model=model))["unchanged"] == 1
    assert model.complete.await_count == 1
    key = row.id
    with pytest.raises(HTTPException) as exc:
        await decide(db, "nap-trial", key, Decision(action="approve"))
    assert exc.value.status_code == 422
    await db.rollback()
    last = await db.scalar(select(ConversationTurn).order_by(ConversationTurn.created_at.desc()))
    fix = "请重新连接掌机的外接显示器并检查显示设置。"
    db.add(
        Feedback(
            tenant_id="nap-trial",
            turn_id=last.id,
            method="draft_id",
            original="请人工处理",
            correction=fix,
            created_at=now + timedelta(minutes=4),
        )
    )
    await add("已经解决了", 5, "300003")
    await scan(db, cfg, scope, model=model)
    assert not (await db.get(Candidate, key, populate_existing=True)).answer
    await add("已经解决了", 6)
    model.complete.return_value = "1"
    assert (await scan(db, cfg, scope, model=model))["confirmed"] == 1
    row = await db.get(Candidate, key, populate_existing=True)
    assert row.answer == fix and "200002" not in str(model.complete.await_args)
    await decide(db, "nap-trial", key, Decision(action="edit", answer=fix + "请核对型号。"))
    await db.commit()
    await add("又黑屏了", 7)
    await scan(db, cfg, scope, model=model)
    row = await db.get(Candidate, key, populate_existing=True)
    assert LOCK in row.sources and row.answer.endswith("请核对型号。")
    assert not await db.scalar(select(KnowledgeDocument))
    assert not await db.scalar(select(ReplyDraft))


async def test_history_and_gap(db_session, monkeypatch, tmp_path):
    from erp_agent.api.v1.product_gaps import gaps
    from erp_agent.channels.ingestion import token
    from erp_agent.db.models import ProductCheck
    from erp_agent.learning import fault_worker

    cfg = get_settings()
    for k, v in dict(
        trial_doubao=True, learning_enabled=True, default_tenant_id="nap-trial"
    ).items():
        monkeypatch.setattr(cfg, k, v)
    now = utcnow() - timedelta(hours=1)
    cid = "lab-100001-private:200002"
    thread = token(cfg, "nap-trial", "onebot_v11", "100001", cid)
    db = db_session
    turn = ConversationTurn(
        tenant_id="nap-trial",
        platform="qq",
        conversation_id=cid,
        external_user_id="200002",
        user_message="KTR1摇杆漂移",
        created_at=now,
        metadata_json={"message_ids": ["5"]},
    )
    db.add(turn)
    await db.flush()
    db.add(
        ReplyDraft(
            tenant_id="nap-trial",
            id=turn.id,
            adapter="onebot_v11",
            receipt="6",
            status="replied",
            score=1.0,
        )
    )
    db.add(
        ProductCheck(
            id=token(cfg, thread, "5"),
            tenant_id="nap-trial",
            product="机型待确认",
            question="掌机摇杆漂移怎么办？",
            origin="私聊",
            sent_at=now,
        )
    )
    await db.commit()

    def event(i, text, user):
        return dict(
            message_id=i,
            message_type="private",
            user_id=user,
            time=int(now.timestamp()) + i,
            message=[dict(type="text", data={"text": text})],
        )

    messages = [event(6, FIX, 100001), event(7, "已经好了", 200002)]
    monkeypatch.setattr(fault_worker, "history", lambda folder, peer: messages)
    model = AsyncMock()
    model.complete.return_value = "1"
    scope = Scope("100001", "all")
    await scan(db, cfg, scope, model=model, folder=tmp_path)
    assert not (await db.scalar(select(Candidate))).answer
    assert (await gaps(db, "nap-trial"))[0]["product"] == "KTR1"
    messages.extend([event(8, FIX, 100001), event(9, "现在正常了", 200002)])
    await scan(db, cfg, scope, model=model, folder=tmp_path)
    row = await db.scalar(select(Candidate).execution_options(populate_existing=True))
    assert row.answer == FIX
    await decide(db, "nap-trial", row.id, Decision(action="reject"))
    await db.commit()
    assert (await scan(db, cfg, scope, model=model, folder=tmp_path))["unchanged"] == 1

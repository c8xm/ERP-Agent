from datetime import timedelta
from unittest.mock import AsyncMock

from sqlalchemy import select

from erp_agent.api.v1.reviews import Decision, decide
from erp_agent.channels import case_memory
from erp_agent.channels.nap_lab import Scope, Trial
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import (
    Candidate,
    ConversationTurn,
    KnowledgeVersion,
    RawMessage,
    ReplyDraft,
    Usage,
)
from erp_agent.learning.local_quotes import TENANT, collect, pair
from erp_agent.learning.qq_semantic import CONTACT_TITLE

Q = "KTR1 蓝牙手柄怎么配对？"
A = "先让手柄进入配对模式，再从蓝牙页面选择设备。"


def test_uncertain():
    assert pair(Q, A)
    for answer in (
        "应该是从蓝牙页面选择手柄配对。",
        "KTR2 的蓝牙手柄只支持这种连接。",
        "掌机的电池容量要查看机身规格。",
        A + "请加微信。",
        A + "请发订单号。",
    ):
        assert not pair(Q, answer)


async def test_offline_quotes(db_session):
    db = db_session
    now = utcnow()

    def message(key, role, who, room, delay=0):
        return RawMessage(
            id=key,
            tenant_id=TENANT,
            role=role,
            conversation_key=room,
            sender_key=who,
            body=Q if key == "question" else A,
            quote_key=None if key == "question" else "question",
            sent_at=now + timedelta(seconds=delay),
            expires_at=now + timedelta(hours=1),
        )

    db.add_all(
        [
            message("question", "group_peer", "a", "room"),
            message("other", "group_peer", "b", "elsewhere"),
            message("private", "customer", "b", "room"),
            message("self", "group_peer", "a", "room"),
            message("late", "group_admin", "b", "room", 601),
        ]
    )
    await db.commit()
    db.add(
        Usage(
            tenant_id=TENANT,
            status="overdue",
            model="fake",
            purpose="health_probe",
            client_key="local",
            tokens=0,
        )
    )
    await db.commit()
    assert await collect(db) == 0
    db.add(message("answer", "group_peer", "b", "room", 3))
    await db.commit()
    assert await collect(db) == 1
    row = await db.scalar(select(Candidate))
    assert row.status == "pending" and row.sources[:2] == ["question", "answer"]
    row.answer = "人工修改"
    await db.commit()
    assert await collect(db) == 0
    assert row.answer == "人工修改" and not await db.scalar(select(KnowledgeVersion))
    assert not await db.scalar(select(ReplyDraft))
    assert not await db.scalar(select(RawMessage).where(RawMessage.processed.is_(True)))


async def test_contact_with_past_case(db_session, session_factory, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "default_tenant_id", TENANT)
    monkeypatch.setattr(cfg, "trial_doubao", True)
    monkeypatch.setattr(
        case_memory,
        "recall",
        AsyncMock(return_value={"model": "KTR1", "fault": "黑屏", "steps": ["重启"]}),
    )
    answer = "请在当前私聊中说明掌机型号和遇到的问题，客服会进一步核实。请勿发送密码或验证码。"
    db_session.add(
        Candidate(
            id="support",
            tenant_id=TENANT,
            question=CONTACT_TITLE,
            answer=answer,
            sources=[],
            confidence=1,
        )
    )
    await db_session.commit()
    await decide(db_session, TENANT, "support", Decision(action="approve"))
    await db_session.commit()
    lab = Trial(Scope("100001", "all"), session_factory)
    for i, text in enumerate(["怎么找真人客服", "怎样联络客服？·"]):
        await lab.accept(
            dict(
                self_id=100001,
                user_id=200002,
                message_type="private",
                sub_type="friend",
                post_type="message",
                message_id=10 + i,
                message=[dict(type="text", data=dict(text=text))],
            )
        )
        await lab.flow.flush_pending()
    rows = list(await db_session.scalars(select(ConversationTurn)))
    assert len(rows) == 2
    for turn in rows:
        draft = await db_session.get(ReplyDraft, turn.id)
        assert draft.status == "draft" and not draft.receipt
        assert "当前私聊" in turn.ai_draft and "说明掌机型号" not in turn.ai_draft
        assert "请勿发送密码或验证码" in turn.ai_draft
        assert turn.metadata_json["needs_human"] and not turn.final_reply

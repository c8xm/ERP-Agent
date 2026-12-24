import json

from sqlalchemy import select

from erp_agent.channels.nap_lab import Scope
from erp_agent.core.config import get_settings
from erp_agent.db.models import Candidate, KnowledgeDocument, RawMessage, ReplyDraft
from erp_agent.learning.nap_history import collect, learn_private, save_group
from erp_agent.llm import OpenAIProvider

scope = Scope("100001", "all")


def event(n, text, kind="group", sender=200002):
    return dict(
        message_id=n,
        message_seq=n,
        time=1700000000 + n,
        message_type=kind,
        group_id=600006,
        user_id=sender,
        message=[dict(type="text", data=dict(text=text))],
    )


async def test_paginate_and_no_draft(db_session):
    cfg = get_settings()
    calls = []

    async def query(action, peer, cursor):
        assert action == "get_group_msg_history"
        calls.append(cursor)
        return [
            event(i, "固件升级前如何备份？")
            for i in (range(101, 1, -1) if cursor == "0" else [2, 1])
        ]

    rows, total = await collect(query, scope, cfg, "group", "600006", 3)
    assert total == len(rows) == 101 and calls == ["0", "2", "1"]
    assert await save_group(db_session, rows) == 101
    assert await save_group(db_session, rows) == 0
    assert not await db_session.scalar(select(ReplyDraft))
    assert not await db_session.scalar(select(KnowledgeDocument))


async def test_nested_sender_and_short_pages():
    async def query(action, peer, cursor):
        if cursor == "1":
            return []
        msg = event(2 if cursor == "0" else 1, "掌机如何更新系统固件？")
        msg["sender"] = {"user_id": msg.pop("user_id")}
        del msg["message_seq"]
        return [msg]

    rows, count = await collect(query, scope, get_settings(), "group", "600006", 4)
    assert len(rows) == count == 2


async def test_private(db_session, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_internal_ids", "400004")
    monkeypatch.setattr(cfg, "trial_doubao", True)
    monkeypatch.setattr(cfg, "llm_api_key", "fake")

    async def query(action, peer, cursor):
        assert action == "get_friend_msg_history" and peer == "200002"
        return [
            event(1, "掌机固件版本怎么查看？电话13800138000", "private"),
            event(2, "请进入系统设置查看设备型号和固件版本。", "private", 100001),
            event(3, "手机号13800138000", "private", 300003),
        ]

    async def complete(self, tenant, client, purpose, system, prompt):
        assert purpose == "learning" and "13800138000" not in prompt
        assert set(json.loads(prompt)) == {"q", "a"}
        return prompt

    monkeypatch.setattr(OpenAIProvider, "complete", complete)
    assert await collect(query, scope, cfg, "private", "400004", 1) == ([], 0)
    rows, total = await collect(query, scope, cfg, "private", "200002", 1)
    assert total == 3 and len(rows) == 2
    assert await learn_private(db_session, rows) == 1
    candidate = (await db_session.scalars(select(Candidate))).one()
    assert candidate.status == "pending" and "历史私聊·本人" in candidate.sources
    assert not (await db_session.scalar(select(RawMessage))).body
    assert not await db_session.scalar(select(ReplyDraft))
    assert not await db_session.scalar(select(KnowledgeDocument))

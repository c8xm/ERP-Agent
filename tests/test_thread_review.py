from datetime import timedelta

import pytest
from sqlalchemy import select

from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, GroupInsight, KnowledgeDocument, RawMessage, ReplyDraft
from erp_agent.learning.thread_candidates import stage, verify
from erp_agent.learning.thread_review import TENANT, decode, fingerprint, prompt, snapshot, windows


def pair(n, body):
    fields = dict(
        id=str(n),
        tenant_id=TENANT,
        conversation_key="private-key",
        sender_key="sender" + str(n),
        sent_at=utcnow() + timedelta(seconds=n),
    )
    return RawMessage(
        **fields, role="group_peer", body=body, mentions=[], expires_at=utcnow() + timedelta(days=1)
    ), GroupInsight(
        **fields, summary="", source="群友经验", category="其他", product="未知", kind="X"
    )


def test_windows():
    rows = [pair(i, "掌机怎么开机？电话13800138000") for i in range(70)]
    rows[4][1].kind = "blocked"
    rows[6][0].conversation_key = "other"
    batches = list(windows(rows))
    assert len(batches) == 3 and 4 not in batches[0] and 6 not in batches[0]
    msg = prompt(rows, batches[0])
    assert "13800138000" not in msg and "sender" not in msg and "private-key" not in msg
    assert "【行1】" in msg
    assert decode('[[1,[2],"固件怎么升级","检查版本"]]', [4, 5])[0][:2] == [4, [5]]
    assert decode('[[1,[3],"固件怎么升级","检查版本"]]', [4, 5]) == []


async def test_pending_only(db_session):
    for i, body in enumerate(["掌机屏幕多大?", "6寸", "对,6英寸"]):
        db_session.add_all(pair(i, body))
    await db_session.commit()
    rows = await snapshot(db_session, 3)
    choice = [0, [1, 2], "掌机屏幕多大?", "群友表示屏幕是6英寸,有待核实。", "未知", "配置性能"]
    for field, bad in [
        ("sender_key", "sender0"),
        ("conversation_key", "else"),
        ("body", "听说是6寸"),
    ]:
        row = rows[1][0]
        orig = getattr(row, field)
        setattr(row, field, bad)
        with pytest.raises(ValueError):
            verify(rows, choice)
        setattr(row, field, orig)
    with pytest.raises(ValueError):
        verify(rows, [*choice[:3], "屏幕尺寸由厂商确认为9英寸。", *choice[4:]])
    manifest = dict(snapshot=fingerprint(rows), selected=[choice])
    assert await stage(db_session, rows, manifest) == 1
    assert await stage(db_session, rows, manifest) == 0
    assert (await db_session.scalar(select(Candidate))).status == "pending"
    assert not await db_session.scalar(select(KnowledgeDocument))
    assert not await db_session.scalar(select(ReplyDraft))

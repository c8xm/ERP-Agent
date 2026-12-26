import time

import pytest
from sqlalchemy import select

from erp_agent.channels.nap_lab import Scope, Trial
from erp_agent.core.config import get_settings
from erp_agent.db.models import ConversationTurn, RawMessage, ReplyDraft
from erp_agent.learning.private_audit import reconcile


def event(mid, stamp, text, **kw):
    return {
        **dict(
            post_type="message",
            message_type="private",
            sub_type="friend",
            message_id=mid,
            self_id=100001,
            user_id=200002,
            time=stamp,
            message=[dict(type="text", data={"text": text})],
        ),
        **kw,
    }


def setup(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "default_tenant_id", "nap-trial")
    scope = Scope("100001", "all")
    now = int(time.time())
    grant = dict(
        start=now - 300,
        until=now + 120,
        peer="200002",
        account=scope.account,
        mode="smart",
        code="ABCDEF",
    )
    return cfg, scope, grant, now


async def test_private_history_recovery_never_sends(db_session, monkeypatch):
    cfg, scope, g, now = setup(monkeypatch)
    original = event(80, now - 180, "测试ABCDEF 我的掌机是KTR1")
    items = [original, event(80, now - 170, "摇杆漂移"), event(80, now - 169, "已经重启了")]
    logs = [
        dict(time=now - 179, text="测试ABCDEF 我的掌机是KTR1"),
        dict(time=now - 150, text="还是不行"),
    ]

    async def check():
        return await reconcile(db_session, cfg, scope, g, items, logs, now)

    report = await check()
    assert report["recovered"] == 4
    assert (await check())["recovered"] == 0
    assert (await check())["total"] == 4
    turns = (await db_session.scalars(select(ConversationTurn))).all()
    assert len(turns) == 4 and all(
        t.metadata_json["needs_human"] and not t.final_reply and "ABCDEF" not in t.user_message
        for t in turns
    )
    drafts = (await db_session.scalars(select(ReplyDraft))).all()
    assert len(drafts) == 4 and all(d.status == "handoff" and not d.receipt for d in drafts)
    items.append(event(81, now - 170, "摇杆漂移"))
    assert (await check())["recovered"] == 1
    assert (await check())["total"] == 5


async def test_no_cross_scope_or_recent_events(db_session, monkeypatch):
    cfg, scope, g, now = setup(monkeypatch)
    items = [
        event(1, now - 180, "不应补采", **kw)
        for kw in (
            {"user_id": 100001},
            {"user_id": 300003},
            {"self_id": 400004},
            {"message_type": "group", "group_id": 123456},
            {"sub_type": "group"},
            {"post_type": "message_sent"},
        )
    ]
    items.extend([event(2, now - 301, "测试"), event(3, now - 10, "KTR1")])
    report = await reconcile(db_session, cfg, scope, g, items, [], now)
    assert report["pending"] == 1 and report["recovered"] == 0
    monkeypatch.setattr(cfg, "qq_internal_ids", g["peer"])
    with pytest.raises(ValueError):
        await reconcile(db_session, cfg, scope, g, items, [], now)
    assert not await db_session.scalar(select(RawMessage))


async def test_live_text_skipped_and_filter_reasons(db_session, session_factory, monkeypatch):
    cfg, scope, g, now = setup(monkeypatch)
    trial = Trial(scope, session_factory)
    for kw, reason in [
        ({"self_id": 300003}, "wrong_account"),
        ({"sub_type": "other"}, "non_friend"),
        ({"message": []}, "no_text"),
    ]:
        assert await trial.accept(event(3, now - 180, "KTR1", **kw)) == "ignored"
        assert trial.filter_reason == reason
    msg = event(44, now - 180, "摇杆漂移")
    assert await trial.accept(msg) == "buffered"
    await trial.flow.flush_pending()
    assert await trial.accept(msg) == "duplicate"
    result = await reconcile(
        db_session, cfg, scope, g, [msg], [dict(time=now - 179, text="摇杆漂移")], now
    )
    assert result["seen"] == 1 and result["recovered"] == 0

import json
import time
from unittest.mock import Mock

from sqlalchemy import select

from erp_agent.channels.friend_test import FriendTest
from erp_agent.channels.nap_lab import Scope, Trial
from erp_agent.core.config import get_settings
from erp_agent.db.models import RawMessage, ReplyDraft


async def test_private_once(db_session, session_factory, tmp_path, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "default_tenant_id", "nap-trial")
    monkeypatch.setattr(cfg, "trial_group_analysis", True)
    monkeypatch.setattr(cfg, "trial_doubao", False)
    monkeypatch.setattr(cfg, "llm_api_key", None)
    gate = FriendTest(tmp_path)
    gate.folder.mkdir()
    now = int(time.time())
    grant = dict(account="100001", peer="200002", start=now - 1, until=now + 300, code="ABCDEF")
    (gate.folder / "grant.json").write_text(json.dumps(grant))
    send = Mock(return_value="acknowledged")
    assert gate.status()["state"] == "armed"
    monkeypatch.setattr(gate, "dispatch", send)
    trial = Trial(Scope("100001", "all"), session_factory, friend_test=gate)

    def event(mid, **kw):
        return dict(
            dict(
                self_id=100001,
                user_id=200002,
                post_type="message",
                message_id=mid,
                message_type="private",
                time=now,
                has_other=False,
                sub_type="friend",
                message=[dict(type="text", data={"text": "测试ABCDEF"})],
            ),
            **kw,
        )

    assert await trial.accept(event(1, self_id=300003)) == "ignored"
    group = event(2, message_type="group", group_id=400004)
    group["message"].append({"type": "at", "data": {"qq": "100001"}})
    assert await trial.accept(group) == "collected"
    assert await trial.accept(event(3, user_id=300003)) == "buffered"
    assert await trial.accept(event(4, time=now - 60)) == "buffered"
    assert await trial.accept(event(5, has_other=True)) == "buffered"
    assert (
        await trial.accept(event(6, message=[dict(type="text", data={"text": "普通私聊"})]))
        == "buffered"
    )
    await trial.flow.flush_pending()
    send.assert_not_called()
    assert await trial.accept(event(7)) == "test_acknowledged"
    assert await trial.accept(event(7)) == "duplicate"
    assert await trial.accept(event(8)) == "test_duplicate"
    send.assert_called_once_with("ABCDEF")
    assert gate.status()["state"] == "acknowledged"
    drafts = (await db_session.scalars(select(ReplyDraft))).all()
    assert len(drafts) == 2 and all(not d.receipt for d in drafts)
    assert await db_session.scalar(select(RawMessage).where(RawMessage.role == "group_peer"))

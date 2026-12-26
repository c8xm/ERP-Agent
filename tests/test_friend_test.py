import json
import subprocess
import time
from unittest.mock import Mock

from sqlalchemy import select

from erp_agent.channels.friend_test import FriendTest
from erp_agent.channels.nap_lab import Scope, Trial
from erp_agent.core.config import get_settings
from erp_agent.db.models import RawMessage, ReplyDraft


def test_container_result(tmp_path, monkeypatch):
    gate = FriendTest(tmp_path)
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    for stdout, rc, expected in [
        (b"acknowledged:-1234\n", 0, "acknowledged:-1234"),
        (b"acknowledged:1234", 1, "unknown"),
        (b"acknowledged:0", 0, "unknown"),
        (b"lock_failed", 1, "lock_failed"),
        (b"rejected", 1, "rejected"),
        (b"unexpected error body", 1, "unknown"),
    ]:
        run.return_value = subprocess.CompletedProcess([], rc, stdout)
        assert gate.dispatch("ABCDEF") == expected
    run.side_effect = subprocess.TimeoutExpired("docker", 24)
    assert gate.dispatch("ABCDEF") == "unknown"
    assert run.call_count == 7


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
    send = Mock(return_value="acknowledged:1234")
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
    assert gate.status()["receipt"] == "1234"
    grant["code"] = "XYZABC"
    (gate.folder / "grant.json").write_text(json.dumps(grant))
    assert await trial.accept(event(9)) == "test_retired"
    await trial.flow.flush_pending()
    send.assert_called_once()
    assert gate.status()["state"] == "armed"
    send.return_value = "lock_failed"
    fresh = event(10, message=[dict(type="text", data={"text": "测试XYZABC"})])
    assert await trial.accept(fresh) == "test_lock_failed"
    assert gate.status()["state"] == "lock_failed"
    assert gate.status()["receipt"] is None
    assert await trial.accept(dict(fresh, message_id=11)) == "test_duplicate"
    assert send.call_count == 2
    drafts = (await db_session.scalars(select(ReplyDraft))).all()
    assert len(drafts) == 2 and all(not d.receipt for d in drafts)
    assert await db_session.scalar(select(RawMessage).where(RawMessage.role == "group_peer"))

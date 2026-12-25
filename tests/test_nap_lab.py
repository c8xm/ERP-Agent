import os

import pytest
from sqlalchemy import select

from erp_agent.channels.nap_lab import Scope, Trial
from erp_agent.core.config import Settings, get_settings
from erp_agent.db.models import RawMessage, ReplyDraft, Usage
from erp_agent.learning.pipeline import SelfLearningPipeline


def event(mid, text, **kw):
    return dict(
        dict(
            self_id=100001,
            user_id=200002,
            message_type="group",
            group_id=600006,
            post_type="message",
            message_id=mid,
            message=[dict(type="text", data=dict(text=text))],
        ),
        **kw,
    )


async def test_recycled_id(session_factory, db_session, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "default_tenant_id", "nap-trial")
    monkeypatch.setattr(cfg, "trial_group_analysis", True)
    lab = Trial(Scope("100001", "all"), session_factory)
    first = event(3, "第一条", time=1700000000)
    second = event(3, "第一条", time=1700000010)
    third = event(3, "第二条", time=1700000010)
    fourth = event(3, "第二条", time=1700000011, user_id=300003)
    for item in [first, second, third, fourth]:
        assert await lab.accept(item) == "collected"
    lab = Trial(lab.scope, session_factory)
    for item in [second, first, fourth, third]:
        assert await lab.accept(item) == "duplicate"
    answer = event(4, "引用最新", time=1700000012)
    answer["message"].insert(0, dict(type="reply", data=dict(id=3)))
    assert await lab.accept(answer) == "collected"
    rows = (await db_session.scalars(select(RawMessage).order_by(RawMessage.sent_at))).all()
    assert len(rows) == 5 and rows[-1].quote_key == rows[-2].id
    assert not await db_session.scalar(select(ReplyDraft))


def test_reconcile(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from scripts.recover_group import reconcile

    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_internal_ids", "400004")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    args = (Scope("100001", "all"), cfg, start, start + timedelta(minutes=1))
    line = "[2026-01-01T00:00:01.000Z] 接收 <- 群聊 [群600006] [用户200002]： "
    lines = [
        line + "[image]",
        line + "掌机 13800138000",
        line + "掌机 13800138000",
        line.replace("200002", "400004") + "内部",
        line.replace("群聊", "私聊") + "私聊",
    ]
    counts, rows = reconcile(lines, [], *args)
    assert (
        counts["eligible"]
        == counts["possible_replay"]
        == counts["no_text"]
        == counts["excluded"]
        == 1
    )
    assert "13800138000" not in rows[0].body
    rows[0].created_at = start
    assert reconcile(lines, rows, *args)[1] == []


async def test_scope(session_factory, db_session, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_internal_ids", "400004")
    lab = Trial(Scope("100001", "allowlist", groups="600006"), session_factory)
    assert await lab.accept(event(1, "掌机", user_id=400004)) == "excluded"
    assert await lab.accept(event(2, "abc", self_id=300003)) == "ignored"
    assert await lab.accept(event(3, "abc", message_type="private")) == "outside_scope"
    assert await lab.accept(event(4, "abc", user_id=100001)) == "ignored"
    assert await lab.accept(event(5, "abc", group_id=700007)) == "outside_scope"
    assert not await db_session.scalar(select(RawMessage))
    auto = Trial(Scope("100001", "all"), session_factory)
    assert await auto.accept(event(10, "今晚吃什么？")) == "off_topic"
    assert await auto.accept(event(11, "掌机摇杆如何校准？")) == "collected"
    assert (
        await auto.accept(event(12, "掌机怎么升级？", message_type="private", sub_type="group"))
        == "ignored"
    )
    monkeypatch.setattr(cfg, "qq_reply_mode", "auto")
    with pytest.raises(ValueError):
        Trial(Scope("100001"), session_factory)


async def test_trial(session_factory, db_session, api_client, internal_headers, monkeypatch):
    cfg = get_settings()
    live = os.getenv("ERP_TEST_ARK_SYNTHETIC") == "1"
    if live:
        local = Settings()
        assert (
            local.llm_provider == "doubao"
            and local.llm_base_url.rstrip("/") == "https://ark.cn-beijing.volces.com/api/v3"
        )
        for k in ("llm_provider", "llm_base_url", "llm_api_key", "llm_model"):
            monkeypatch.setattr(cfg, k, getattr(local, k))
    lab = Trial(Scope("100001"), session_factory)
    q = "测试掌机固件更新前怎么确认版本？"
    assert await lab.accept(event(1, "hello")) == "outside_scope"
    assert await lab.accept(event(2, q)) == "collected"
    assert await lab.accept(event(2, q)) == "duplicate"
    a = event(3, "测试更新固件前，请在系统设置中核对设备型号和版本。", user_id=300003)
    a["message"].insert(0, dict(type="reply", data=dict(id=2)))
    assert await lab.accept(a) == "collected"
    assert not await db_session.scalar(select(ReplyDraft))
    report = await SelfLearningPipeline(db_session).run_batch(cfg.default_tenant_id)
    assert report.candidates == 1
    h = {**internal_headers, "X-Tenant-ID": cfg.default_tenant_id}
    (item,) = (await api_client.get("/api/v1/reviews", headers=h)).json()
    assert (
        await api_client.post(
            "/api/v1/reviews/" + item["id"], headers=h, json={"action": "approve"}
        )
    ).status_code == 200
    assert await lab.accept(event(4, q, message_type="private")) == "buffered"
    await lab.flow.flush_pending()
    (draft,) = (await api_client.get("/api/v1/drafts", headers=h)).json()
    assert draft["answer"] and draft["evidence"] and not draft["needs_human"]
    if live:
        usage = (await db_session.scalars(select(Usage))).one()
        assert usage.status == "ok" and usage.tokens > 0
        assert "版本" in draft["answer"] or "型号" in draft["answer"]
    b = event(5, "测试我要退款")
    b["message"].insert(0, dict(type="at", data=dict(qq=100001)))
    assert await lab.accept(b) == "buffered"
    await lab.flow.flush_pending()
    drafts = (await api_client.get("/api/v1/drafts", headers=h)).json()
    assert len(drafts) == 2 and any(d["needs_human"] and d["qq_number"] == "200002" for d in drafts)
    assert all(not d.receipt for d in (await db_session.scalars(select(ReplyDraft))).all())

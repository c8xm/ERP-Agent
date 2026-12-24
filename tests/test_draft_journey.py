"""Use an isolated DB and synthetic QA, never send a message or access the desktop."""

import os
from uuid import uuid4

from sqlalchemy import select

from erp_agent.adapters.channels.onebot_v11 import OneBotV11Adapter
from erp_agent.core.config import Settings, get_settings
from erp_agent.db.models import ReplyDraft, Usage


async def test_approved_answer_to_private_draft(
    api_client, db_session, internal_headers, monkeypatch
):
    cfg = get_settings()
    live = os.environ.get("ERP_TEST_ARK_SYNTHETIC") == "1"
    if live:
        local = Settings()
        assert local.llm_provider == "doubao" and local.llm_api_key
        assert local.llm_base_url.rstrip("/") == "https://ark.cn-beijing.volces.com/api/v3"
        for attr in ("llm_provider", "llm_api_key", "llm_base_url", "llm_model"):
            monkeypatch.setattr(cfg, attr, getattr(local, attr))

    async def fail(*args):
        raise AssertionError("Outbound forbidden")

    monkeypatch.setattr(OneBotV11Adapter, "send_reply", fail)
    monkeypatch.setattr(cfg, "qq_internal_ids", "300003,300004")
    h = {**internal_headers, "X-Tenant-ID": cfg.default_tenant_id}

    async def post(endpoint, **body):
        response = await api_client.post("/api/v1/" + endpoint, json=body, headers=h)
        assert response.status_code == 200
        return response.json()

    base = "channels/uia/watch/"
    view = uuid4().hex
    pulse = dict(view=view, state="ready")
    binding = dict(view=view, peer="800008", self_id="100001")
    await post(base + "heartbeat", **pulse)
    group = dict(view=uuid4().hex, kind="group")
    await post(base + "study/pulse", **group)
    await post(base + "study/start", **{**binding, "view": group["view"]}, aliases="staff1,staff2")
    grant = (await post(base + "study/pulse", **group))["grant"]
    question = "掌机固件更新前怎么确认版本？"
    result = await post(
        base + "study/page",
        **group,
        grant=grant,
        title="Test",
        confirmed=True,
        rows=[
            dict(side="peer", speaker="a", text=question),
            dict(side="peer", speaker="b", text="更新固件前，请在系统设置中核对设备型号和版本。"),
        ],
    )
    assert result["created"] == 1
    (candidate,) = (await api_client.get("/api/v1/reviews", headers=h)).json()
    assert not (await api_client.get("/api/v1/drafts", headers=h)).json()
    await post("reviews/" + candidate["id"], action="approve")
    await post(base + "study/pulse")
    await post(base + "bind", **binding)
    grant = (await post(base + "heartbeat", **pulse))["grant"]

    async def change(text):
        return await post(
            base + "change", view=view, grant=grant, message_id=uuid4().hex, own=False, text=text
        )

    assert (await change(question))["status"] == "draft"
    (draft,) = (await api_client.get("/api/v1/drafts", headers=h)).json()
    assert draft["score"] == 1 and draft["evidence"] and draft["answer"]
    assert not draft["needs_human"]
    if live:
        usage = (await db_session.scalars(select(Usage))).one()
        assert usage.status == "ok" and usage.tokens > 0
        assert "版本" in draft["answer"] or "型号" in draft["answer"]
    assert (await change("我要投诉退款"))["status"] == "handoff"
    (task,) = (await api_client.get("/api/v1/drafts?pending_human=true", headers=h)).json()
    assert task["qq_number"] == binding["peer"]
    assert all(not d.receipt for d in (await db_session.scalars(select(ReplyDraft))).all())

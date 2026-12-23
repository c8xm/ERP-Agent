from erp_agent.core.config import get_settings


async def test_mark_and_resolve_qq(api_client, internal_headers, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_allowed_group_ids", "55555")
    h = {**internal_headers, "X-Tenant-ID": cfg.default_tenant_id}
    url = "/api/v1/channels/onebot/events?immediate=true"
    message = dict(
        post_type="message",
        message_type="group",
        group_id=55555,
        self_id=100001,
        user_id=555551,
        message_id=10001,
        sender={"card": "测试玩家"},
        message=[
            {"type": "at", "data": {"qq": "100001"}},
            {"type": "text", "data": {"text": "开机黑屏怎么维修？"}},
        ],
    )
    r = (await api_client.post(url, json=message)).json()
    assert r["status"] == "draft" and "KTR" in r["reply_text"] and "私聊" in r["reply_text"]
    query = "/api/v1/drafts?pending_human=true"
    assert (await api_client.get(query, headers=internal_headers)).json() == []
    (row,) = (await api_client.get(query, headers=h)).json()
    assert row["qq_label"] == "测试玩家" and row["qq_number"] == "555551"
    assert "技术问题" in row["human_reason"] and row["score"] == 0
    resolve = f"/api/v1/drafts/{row['id']}/resolve"
    assert (await api_client.post(resolve, headers=internal_headers)).status_code == 404
    assert (await api_client.post(resolve, headers=h)).status_code == 200
    assert (await api_client.get(query, headers=h)).json() == []
    assert (await api_client.get("/api/v1/drafts", headers=h)).json()[0]["status"] == "draft"
    message.update(message_type="private", message_id=10002, message="我要投诉退款")
    r = (await api_client.post(url, json=message)).json()
    assert r["status"] == "handoff" and "人工客服" in r["reply_text"]
    assert len((await api_client.get(query, headers=h)).json()) == 1

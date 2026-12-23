from erp_agent.core.config import get_settings


async def test_uia_identity(api_client, internal_headers, monkeypatch):
    monkeypatch.setattr(get_settings(), "qq_self_ids", "100")
    url = "/api/v1/channels/uia/events"
    event = dict(
        kind="private", peer="222", sender="333", message_id="m1", text="你好", self_id="100"
    )
    assert (await api_client.post(url, json=event)).status_code == 401
    assert (await api_client.post(url, json=event, headers=internal_headers)).status_code == 422
    event.update(sender="222")
    assert (await api_client.post(url, json=event, headers=internal_headers)).json()[
        "status"
    ] == "draft"


async def test_ark_private_clarification_without_knowledge(
    api_client, internal_headers, monkeypatch
):
    from erp_agent.llm import OpenAIProvider

    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_self_ids", "100")
    monkeypatch.setattr(cfg, "llm_api_key", "mock")
    calls = []

    async def mock(self, tenant, client, purpose, system, prompt):
        calls.append((purpose, prompt))
        return "请问是哪款掌机，开机时屏幕有什么反应？"

    monkeypatch.setattr(OpenAIProvider, "complete", mock)
    event = dict(
        kind="private",
        peer="226",
        sender="226",
        message_id="new",
        text="我叫小明，机器开机黑屏，联系 13800000000",
        self_id="100",
    )
    response = await api_client.post(
        "/api/v1/channels/uia/events", json=event, headers=internal_headers
    )
    assert response.json()["status"] == "draft"
    assert response.json()["receipt"] is None
    assert calls == [("clarification", "设备型号和开机时的现象")]
    event.update(message_id="new2", text="投诉退款")
    response = await api_client.post(
        "/api/v1/channels/uia/events", json=event, headers=internal_headers
    )
    assert response.json()["status"] == "handoff"
    assert len(calls) == 1

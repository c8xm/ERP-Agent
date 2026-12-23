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

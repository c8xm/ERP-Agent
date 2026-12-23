from sqlalchemy import select

from erp_agent.core.config import get_settings
from erp_agent.db.models import RawMessage


async def test_group_collection_without_reply(api_client, db_session, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_allowed_group_ids", "456")
    monkeypatch.setattr(cfg, "qq_internal_ids", "999")
    url = "/api/v1/channels/onebot/events?immediate=true"
    msg = dict(
        post_type="message",
        message_type="group",
        group_id=456,
        self_id=123,
        user_id=789,
        message_id=44,
        raw_message="固件怎么更新 13800000000",
        tenant_id="untrusted",
    )
    for status in ["collected", "duplicate"]:
        assert (await api_client.post(url, json=msg)).json()["status"] == status
    msg.update(user_id=999, message_id=45)
    assert (await api_client.post(url, json=msg)).json()["status"] == "excluded"
    msg.update(post_type="message_sent", message_type="private", user_id=123, target_id=999)
    assert (await api_client.post(url, json=msg)).json()["status"] == "excluded"
    row = (await db_session.scalars(select(RawMessage))).one()
    assert row.tenant_id == cfg.default_tenant_id
    assert "[PHONE]" in row.body and "13800000000" not in row.body

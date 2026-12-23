import httpx

from erp_agent.adapters.channels.qq_official import OfficialQQ
from erp_agent.channels.ingestion import ingest
from erp_agent.core.config import Settings
from erp_agent.ports.channel import ChannelReply


async def test_full_group_event_and_reply(db_session):
    cfg = Settings(qq_app_id="123", qq_allowed_group_ids="group1")

    def mock(req):
        if req.url.path.startswith("/app/"):
            return httpx.Response(200, json=dict(access_token="test", expires_in=120))
        assert req.url.path == "/v2/groups/group1/messages"
        assert req.headers["Authorization"] == "QQBot test"
        return httpx.Response(200, json={"id": "result"})

    async with httpx.AsyncClient(
        base_url="https://example.test", transport=httpx.MockTransport(mock)
    ) as client:
        adapter = OfficialQQ(cfg, client)
        data = dict(
            id="one",
            group_openid="group1",
            author={"member_openid": "u"},
            content="更新",
            mentions=[{"scope": "all"}],
        )
        event = {"t": "GROUP_MESSAGE_CREATE", "d": data}
        msg = await adapter.parse_inbound(event, default_tenant_id="t")
        assert await ingest(db_session, msg, cfg) == "collected"
        data.update(id="two", mentions=[{"is_you": True, "scope": "single"}])
        msg = await adapter.parse_inbound(event, default_tenant_id="t")
        assert await ingest(db_session, msg, cfg) is None
        receipt = await adapter.send_reply(
            ChannelReply(
                tenant_id="t",
                platform="qq",
                conversation_id=msg.conversation_id,
                recipient_external_id="u",
                text="hi",
                reply_to_message_id="two",
            )
        )
        assert receipt.external_message_id == "result"

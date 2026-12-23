from erp_agent.adapters.channels.onebot_v11 import OneBotV11Adapter
from erp_agent.db.models import ConversationTurn, ReplyDraft


async def test_drafts_never_dispatch(api_client, db_session, monkeypatch):
    async def forbidden(*args):
        raise AssertionError("Unexpected outbound transport")

    monkeypatch.setattr(OneBotV11Adapter, "send_reply", forbidden)
    for i, (text, status) in enumerate([("咨询质保", "draft"), ("退款投诉", "handoff")]):
        result = (
            await api_client.post(
                "/api/v1/channels/onebot/events?immediate=true",
                json=dict(
                    post_type="message",
                    message_type="private",
                    user_id=1919,
                    self_id=42,
                    raw_message=text,
                    message_id=100 + i,
                ),
            )
        ).json()
        assert result["status"] == status
        assert (await db_session.get(ReplyDraft, result["turn_id"])).status == status
        assert (await db_session.get(ConversationTurn, result["turn_id"])).final_reply is None

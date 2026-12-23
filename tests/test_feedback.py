from erp_agent.core.config import get_settings
from erp_agent.db.models import ConversationTurn


async def test_group_wrong_last_author(api_client, db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "qq_allowed_group_ids", "412")

    async def post(sender, seq, segments):
        return (
            await api_client.post(
                "/api/v1/channels/onebot/events?immediate=true",
                json={
                    "post_type": "message_sent" if sender == 3 else "message",
                    "self_id": 3,
                    "group_id": 412,
                    "user_id": sender,
                    "message_type": "group",
                    "message_id": seq,
                    "message": segments,
                },
            )
        ).json()["turn_id"]

    def at(person):
        return {"type": "at", "data": {"qq": person}}

    first = await post(1, 11, [at(3), {"type": "text", "data": {"text": "屏幕黑屏"}}])
    second = await post(2, 12, [at(3), {"type": "text", "data": {"text": "发货了吗"}}])
    assert (
        await post(3, 13, [at(1), {"type": "text", "data": {"text": "请先确认屏幕是否通电"}}])
        == first
    )
    assert await post(3, 14, [{"type": "text", "data": {"text": "你好"}}]) is None
    assert (await db_session.get(ConversationTurn, second)).final_reply is None

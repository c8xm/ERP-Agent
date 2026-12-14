"""Tests for Direct NapCatQQ OneBot v11 adapter, self-echo filtering, and zero-Docker QQ loop."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections import deque

import httpx
import pytest
from httpx import AsyncClient

from erp_agent.adapters.channels.onebot_v11 import OneBotV11Adapter
from erp_agent.core.config import get_settings
from erp_agent.ports.channel import ChannelPlatform, ChannelReply


@pytest.mark.asyncio
async def test_onebot_v11_adapter_signature_parsing_group_at_and_send() -> None:
    sent_requests: list[tuple[str, dict]] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        sent_requests.append((str(request.url), json.loads(request.content.decode("utf-8"))))
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": {"message_id": 777}})

    echo_ids: deque[str] = deque(maxlen=50)
    adapter = OneBotV11Adapter(
        api_url="http://127.0.0.1:3000",
        access_token="tok-abc",
        webhook_secret="ob-secret",
        group_require_at=True,
        http_transport=httpx.MockTransport(_mock_handler),
        recent_ai_message_ids=echo_ids,
    )

    # 1. HMAC-SHA1 verification
    raw = b'{"post_type":"message"}'
    valid_sig = "sha1=" + hmac.new(b"ob-secret", raw, hashlib.sha1).hexdigest()
    assert adapter.verify_webhook({"X-Signature": valid_sig}, raw) is True
    assert adapter.verify_webhook({"X-Signature": "sha1=bad"}, raw) is False

    # 2. Heartbeat meta_event ignored
    ignore_hb, reason_hb = adapter.should_ignore_event({"post_type": "meta_event"})
    assert ignore_hb is True
    assert "meta_event" in reason_hb

    # 3. Group message without @bot ignored; with @bot processed
    unmentioned = {
        "post_type": "message",
        "message_type": "group",
        "self_id": 990001,
        "group_id": 88001,
        "user_id": 12345,
        "message_id": 101,
        "message": [{"type": "text", "data": {"text": "随便聊聊"}}],
    }
    assert adapter.should_ignore_event(unmentioned)[0] is True

    mentioned = {
        "post_type": "message",
        "message_type": "group",
        "self_id": 990001,
        "group_id": 88001,
        "user_id": 12345,
        "message_id": 102,
        "sender": {"card": "采购小王"},
        "message": [
            {"type": "at", "data": {"qq": "990001"}},
            {"type": "text", "data": {"text": " KTP-R2 有现货吗？"}},
            {"type": "image", "data": {"url": "https://img.qq.test/a.jpg"}},
        ],
    }
    assert adapter.should_ignore_event(mentioned)[0] is False
    parsed = await adapter.parse_inbound(mentioned, default_tenant_id="default")
    assert parsed.conversation_id == "group:88001"
    assert parsed.text == "KTP-R2 有现货吗？"
    assert parsed.media_urls == ["https://img.qq.test/a.jpg"]
    assert parsed.is_group is True

    # 4. Outbound reply sends to /send_group_msg and records message_id 777 for self-echo filter
    receipt = await adapter.send_reply(
        ChannelReply(
            tenant_id="default",
            platform=ChannelPlatform.QQ,
            conversation_id="group:88001",
            recipient_external_id="12345",
            text="深圳仓现货 42 台",
        )
    )
    assert receipt.accepted is True
    assert receipt.external_message_id == "777"
    assert sent_requests[0][0].endswith("/send_group_msg")
    assert sent_requests[0][1] == {"group_id": 88001, "message": "深圳仓现货 42 台"}

    # 5. Self-echoed `message_sent` with message_id 777 is IGNORED (does NOT silence bot!)
    ignore_echo, reason_echo = adapter.should_ignore_event(
        {
            "post_type": "message_sent",
            "message_type": "group",
            "group_id": 88001,
            "message_id": 777,
            "raw_message": "深圳仓现货 42 台",
        }
    )
    assert ignore_echo is True
    assert reason_echo == "ignored_ai_self_echo"

    # 6. Genuine human `message_sent` with new message_id 778 IS processed as human takeover
    ignore_human, _ = adapter.should_ignore_event(
        {
            "post_type": "message_sent",
            "message_type": "group",
            "group_id": 88001,
            "message_id": 778,
            "raw_message": "我是人工客服，我来跟进",
        }
    )
    assert ignore_human is False


@pytest.mark.asyncio
async def test_onebot_v11_direct_webhook_endpoint_e2e(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
) -> None:
    # Seed SKU + stock in default tenant (matching OneBot default_tenant_id)
    default_internal = {
        "X-Tenant-ID": get_settings().default_tenant_id,
        "X-Internal-API-Key": internal_headers["X-Internal-API-Key"],
    }
    wh = (
        await api_client.post(
            "/api/v1/warehouses",
            headers=default_internal,
            json={"code": "OB-WH", "name": "深圳直发仓", "is_default": True},
        )
    ).json()
    sku = (
        await api_client.post(
            "/api/v1/skus",
            headers=default_internal,
            json={
                "sku_code": "R2-LITE",
                "name": "KT R2 Lite",
                "list_price": "1299.00",
                "cost_price": "555.00",
            },
        )
    ).json()
    await api_client.post(
        "/api/v1/inventory/inbound",
        headers=default_internal,
        json={
            "warehouse_id": wh["id"],
            "sku_id": sku["id"],
            "quantity": 19,
            "idempotency_key": "ob-init-19",
        },
    )

    # 1. Heartbeat ignored cleanly
    hb = await api_client.post(
        "/api/v1/channels/onebot/events?immediate=true",
        json={"post_type": "meta_event", "meta_event_type": "heartbeat"},
    )
    assert hb.status_code == 200
    assert hb.json()["status"].startswith("ignored_post_type")

    # 2. Private QQ message queries live stock & never leaks cost_price
    dm = await api_client.post(
        "/api/v1/channels/onebot/events?immediate=true",
        json={
            "post_type": "message",
            "message_type": "private",
            "self_id": 990001,
            "user_id": 20008888,
            "message_id": 5001,
            "raw_message": "R2-LITE 还有多少现货？多少钱？",
        },
    )
    assert dm.status_code == 200
    dm_body = dm.json()
    assert dm_body["status"] == "replied"
    assert "19" in dm_body["reply_text"]
    assert "1299" in dm_body["reply_text"]
    assert "555" not in dm_body["reply_text"]

    # 3. Real human sends reply in same QQ DM (`message_sent`) -> 30-min silence activated
    human = await api_client.post(
        "/api/v1/channels/onebot/events?immediate=true",
        json={
            "post_type": "message_sent",
            "message_type": "private",
            "self_id": 990001,
            "user_id": 990001,
            "target_id": 20008888,
            "message_id": 5002,
            "raw_message": "老板我亲自来跟你对接折扣价",
        },
    )
    assert human.status_code == 200
    assert human.json()["status"] == "human_takeover_activated"
    assert human.json()["silence_remaining_seconds"] == 1800

    # 4. Subsequent customer message in same DM is silenced
    silenced = await api_client.post(
        "/api/v1/channels/onebot/events?immediate=true",
        json={
            "post_type": "message",
            "message_type": "private",
            "self_id": 990001,
            "user_id": 20008888,
            "message_id": 5003,
            "raw_message": "好的麻烦啦",
        },
    )
    assert silenced.status_code == 200
    assert silenced.json()["status"] == "silenced"
    assert silenced.json()["reply_text"] is None

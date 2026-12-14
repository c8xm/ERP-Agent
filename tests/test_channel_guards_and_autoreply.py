"""Tests for 2.5s message debounce, 30-min human takeover silence guard, and QQ auto-reply loop."""

from __future__ import annotations

import asyncio

import pytest
from httpx import AsyncClient

from erp_agent.channels.guards import AggregatedMessage, HumanTakeoverGuard, MessageDebouncer
from erp_agent.core.config import get_settings
from erp_agent.ports.channel import ChannelMessage, ChannelPlatform


@pytest.mark.asyncio
async def test_message_debouncer_merges_rapid_burst_into_single_callback() -> None:
    flushed: list[AggregatedMessage] = []

    async def _on_flush(agg: AggregatedMessage) -> None:
        flushed.append(agg)

    debouncer = MessageDebouncer(debounce_seconds=0.08, on_flush=_on_flush)

    for idx, text in enumerate(["在吗", "KTP-R2 有现货吗", "顺丰包邮吗"], start=1):
        await debouncer.push(
            ChannelMessage(
                tenant_id="t1",
                platform=ChannelPlatform.QQ,
                adapter_name="langbot_proxy",
                external_message_id=f"m-{idx}",
                conversation_id="conv-100",
                external_user_id="qq-888",
                text=text,
            )
        )
        await asyncio.sleep(0.02)

    await asyncio.sleep(0.15)
    assert len(flushed) == 1
    assert flushed[0].merged_text == "在吗\nKTP-R2 有现货吗\n顺丰包邮吗"
    assert flushed[0].message_ids == ["m-1", "m-2", "m-3"]


@pytest.mark.asyncio
async def test_human_takeover_silence_guard_30m_ttl_and_release() -> None:
    guard = HumanTakeoverGuard(default_ttl_seconds=1800)

    silenced, rem = await guard.is_silenced("t1", "qq", "group-1")
    assert (silenced, rem) == (False, 0)

    ttl = await guard.activate_silence("t1", "qq", "group-1")
    assert ttl == 1800

    silenced, rem = await guard.is_silenced("t1", "qq", "group-1")
    assert silenced is True
    assert 1790 <= rem <= 1800

    # Other conversations or tenants remain unaffected
    other_silenced, _ = await guard.is_silenced("t1", "qq", "group-2")
    assert other_silenced is False

    await guard.release_silence("t1", "qq", "group-1")
    silenced_after, _ = await guard.is_silenced("t1", "qq", "group-1")
    assert silenced_after is False


@pytest.mark.asyncio
async def test_langbot_events_qq_auto_reply_and_human_silence_loop(
    api_client: AsyncClient,
    internal_headers: dict[str, str],
) -> None:
    settings = get_settings()
    webhook_headers = {"X-Webhook-Secret": settings.langbot_webhook_secret}

    # Seed static FAQ
    await api_client.post(
        "/api/v1/knowledge/documents",
        headers=internal_headers,
        json={
            "title": "发货时间与快递",
            "content": "每天 16:00 前付款当天顺丰发出，偏远地区默认空运。",
            "category": "policy",
        },
    )

    # 1. Customer sends QQ message -> AI auto-replies immediately when ?immediate=true
    r1 = await api_client.post(
        "/api/v1/channels/langbot/events?immediate=true",
        headers=webhook_headers,
        json={
            "tenant_id": "tenant_alpha",
            "platform": "qq",
            "message_id": "qq-1",
            "conversation_id": "dm-999111",
            "sender_id": "999111",
            "text": "请问几点截单，发什么快递？",
        },
    )
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["status"] == "replied"
    assert "顺丰" in body1["reply_text"]

    # 2. Human agent steps into the same conversation -> activates 30-min silence guard
    r2 = await api_client.post(
        "/api/v1/channels/langbot/events?immediate=true",
        headers=webhook_headers,
        json={
            "tenant_id": "tenant_alpha",
            "platform": "qq",
            "message_id": "qq-2",
            "conversation_id": "dm-999111",
            "sender_id": "agent_lin",
            "is_from_human_agent": True,
            "text": "您好，我是人工客服小林，今天 17:00 前付款也能帮您加急发顺丰！",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "human_takeover_activated"
    assert r2.json()["silence_remaining_seconds"] == 1800

    # 3. Customer replies again -> AI MUST stay silenced
    r3 = await api_client.post(
        "/api/v1/channels/langbot/events?immediate=true",
        headers=webhook_headers,
        json={
            "tenant_id": "tenant_alpha",
            "platform": "qq",
            "message_id": "qq-3",
            "conversation_id": "dm-999111",
            "sender_id": "999111",
            "text": "好的谢谢小林！",
        },
    )
    assert r3.status_code == 200
    assert r3.json()["status"] == "silenced"
    assert r3.json()["reply_text"] is None

    # 4. Operator releases silence early -> AI resumes
    rel = await api_client.post(
        "/api/v1/channels/silence/release",
        headers=internal_headers,
        json={"platform": "qq", "conversation_id": "dm-999111"},
    )
    assert rel.status_code == 200

    r4 = await api_client.post(
        "/api/v1/channels/langbot/events?immediate=true",
        headers=webhook_headers,
        json={
            "tenant_id": "tenant_alpha",
            "platform": "qq",
            "message_id": "qq-4",
            "conversation_id": "dm-999111",
            "sender_id": "999111",
            "text": "发什么快递？",
        },
    )
    assert r4.status_code == 200
    assert r4.json()["status"] == "replied"

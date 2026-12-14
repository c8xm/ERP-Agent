"""Hexagonal port contract, zero-refactor pluggable registry, and LangBot adapter tests."""

from __future__ import annotations

import pytest

from erp_agent.adapters.channels.langbot_proxy import LangBotProxyAdapter
from erp_agent.core.exceptions import AdapterNotRegisteredError, ValidationError
from erp_agent.ports.channel import (
    BaseChannelAdapter,
    ChannelDeliveryReceipt,
    ChannelMessage,
    ChannelPlatform,
    ChannelReply,
)
from erp_agent.ports.erp import ERPProviderInfo
from erp_agent.ports.registry import ChannelAdapterRegistry, ERPConnectorRegistry


class _DummyWeComAdapter(BaseChannelAdapter):
    adapter_name = "wecom_official"
    platform = ChannelPlatform.WECOM

    def verify_webhook(self, headers: dict[str, str], raw_body: bytes) -> bool:
        return headers.get("x-wecom-sig") == "valid"

    async def parse_inbound(self, payload: dict, *, default_tenant_id: str) -> ChannelMessage:
        return ChannelMessage(
            tenant_id=payload.get("tenant_id", default_tenant_id),
            platform=self.platform,
            adapter_name=self.adapter_name,
            external_message_id=payload["msg_id"],
            conversation_id=payload["chat_id"],
            external_user_id=payload["user_id"],
            text=payload.get("content", ""),
        )

    async def send_reply(self, reply: ChannelReply) -> ChannelDeliveryReceipt:
        return ChannelDeliveryReceipt(
            accepted=True,
            adapter_name=self.adapter_name,
            external_message_id="wecom-sent-1",
        )


def test_erp_registry_zero_refactor_extension() -> None:
    registry = ERPConnectorRegistry()
    info = ERPProviderInfo(
        provider_key="jushuitan",
        display_name="Jushuitan ERP",
        supports_write=True,
    )
    registry.register("jushuitan", lambda **kw: kw, info=info)  # type: ignore[arg-type, return-value]

    assert registry.has("jushuitan")
    assert [p.provider_key for p in registry.list_providers()] == ["jushuitan"]
    assert registry.create("jushuitan", token="abc") == {"token": "abc"}

    with pytest.raises(AdapterNotRegisteredError):
        registry.create("unknown_erp")


@pytest.mark.asyncio
async def test_channel_registry_and_custom_wecom_adapter() -> None:
    registry = ChannelAdapterRegistry()
    registry.register("wecom", lambda: _DummyWeComAdapter())

    adapter = registry.create("wecom")
    assert adapter.verify_webhook({"x-wecom-sig": "valid"}, b"{}") is True
    assert adapter.verify_webhook({"x-wecom-sig": "bad"}, b"{}") is False

    msg = await adapter.parse_inbound(
        {"msg_id": "m1", "chat_id": "c1", "user_id": "u1", "content": "查一下订单"},
        default_tenant_id="t1",
    )
    assert msg.tenant_id == "t1"
    assert msg.platform == ChannelPlatform.WECOM
    assert msg.text == "查一下订单"


@pytest.mark.asyncio
async def test_langbot_proxy_adapter_verify_and_parse() -> None:
    adapter = LangBotProxyAdapter(webhook_secret="secret-123")
    assert adapter.verify_webhook({"X-Webhook-Secret": "secret-123"}, b"") is True
    assert adapter.verify_webhook({"X-Webhook-Secret": "wrong"}, b"") is False

    msg = await adapter.parse_inbound(
        {
            "platform": "qq",
            "message_id": "qq-msg-99",
            "conversation_id": "group-7788",
            "sender_id": "10001234",
            "sender_name": "老客户张总",
            "is_group": True,
            "text": "R2 掌机现货还有多少台？",
            "media_urls": ["https://minio.local/img1.jpg"],
        },
        default_tenant_id="tenant_kt",
    )
    assert msg.tenant_id == "tenant_kt"
    assert msg.platform == ChannelPlatform.QQ
    assert msg.external_user_id == "10001234"
    assert msg.is_group is True
    assert len(msg.media_urls) == 1

    receipt = await adapter.send_reply(
        ChannelReply(
            tenant_id="tenant_kt",
            platform=ChannelPlatform.QQ,
            conversation_id="group-7788",
            recipient_external_id="10001234",
            text="目前深圳仓现货 42 台。",
        )
    )
    assert receipt.accepted is True

    with pytest.raises(ValidationError):
        await adapter.parse_inbound({"platform": "qq"}, default_tenant_id="tenant_kt")

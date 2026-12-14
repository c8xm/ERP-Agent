"""Inbound omnichannel messaging port (BaseChannelAdapter)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ChannelPlatform(StrEnum):
    """Supported omnichannel messaging & commerce platforms."""

    QQ = "qq"
    WECOM = "wecom"
    WECHAT = "wechat"
    FEISHU = "feishu"
    DINGTALK = "dingtalk"
    ECOMMERCE = "ecommerce"
    WEB = "web"


class ChannelCapabilities(BaseModel):
    """Declared transport capabilities of a channel adapter."""

    model_config = ConfigDict(extra="forbid")

    supports_images: bool = True
    supports_files: bool = False
    supports_group_chat: bool = True
    supports_quote_reply: bool = True
    supports_human_takeover_signal: bool = True


class ChannelMessage(BaseModel):
    """Normalized inbound message emitted by any channel adapter."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=64)
    platform: ChannelPlatform
    adapter_name: str = Field(min_length=1, max_length=64)
    external_message_id: str = Field(min_length=1, max_length=128)
    conversation_id: str = Field(min_length=1, max_length=128)
    external_user_id: str = Field(min_length=1, max_length=128)
    external_union_id: str | None = Field(default=None, max_length=128)
    sender_name: str | None = Field(default=None, max_length=128)
    is_group: bool = False
    is_from_human_agent: bool = False
    text: str = ""
    media_urls: list[str] = Field(default_factory=list)
    received_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class ChannelReply(BaseModel):
    """Normalized outbound reply dispatched through a channel adapter."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=64)
    platform: ChannelPlatform
    conversation_id: str = Field(min_length=1, max_length=128)
    recipient_external_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1)
    media_urls: list[str] = Field(default_factory=list)
    reply_to_message_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ChannelDeliveryReceipt(BaseModel):
    """Result of sending an outbound reply through a channel adapter."""

    model_config = ConfigDict(extra="forbid")

    accepted: bool
    adapter_name: str
    external_message_id: str | None = None
    error: str | None = None
    sent_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class BaseChannelAdapter(ABC):
    """Standard hexagonal port for all omnichannel IM & e-commerce gateways.

    Adapters must remain thin transport translators (dumb proxies):
    business rules, debounce, human-takeover silence guards, and AI reasoning
    stay inside the ERP-Agent core.
    """

    adapter_name: str
    platform: ChannelPlatform
    capabilities: ChannelCapabilities = ChannelCapabilities()

    @abstractmethod
    def verify_webhook(self, headers: dict[str, str], raw_body: bytes) -> bool:
        """Verify authenticity of an inbound webhook request."""

    @abstractmethod
    async def parse_inbound(
        self,
        payload: dict[str, Any],
        *,
        default_tenant_id: str,
    ) -> ChannelMessage:
        """Normalize raw platform/proxy payload into a canonical ChannelMessage."""

    @abstractmethod
    async def send_reply(self, reply: ChannelReply) -> ChannelDeliveryReceipt:
        """Dispatch an outbound reply back to the channel transport."""

    async def health_check(self) -> bool:
        """Verify transport reachability (override for live gateways)."""
        return True

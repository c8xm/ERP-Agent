"""Apache-2.0 LangBot + NapCatQQ dumb channel proxy adapter.

Translates webhook payloads forwarded by LangBot (backing QQ via NapCatQQ or
other IM platforms) into canonical `ChannelMessage` objects and sends replies
back via LangBot's outbound callback URL without embedding any business logic.
"""

from __future__ import annotations

import hmac
from typing import Any

import httpx

from erp_agent.core.exceptions import ValidationError
from erp_agent.ports.channel import (
    BaseChannelAdapter,
    ChannelCapabilities,
    ChannelDeliveryReceipt,
    ChannelMessage,
    ChannelPlatform,
    ChannelReply,
)


class LangBotProxyAdapter(BaseChannelAdapter):
    adapter_name = "langbot_proxy"
    platform = ChannelPlatform.QQ
    capabilities = ChannelCapabilities(
        supports_images=True,
        supports_files=True,
        supports_group_chat=True,
        supports_quote_reply=True,
        supports_human_takeover_signal=True,
    )

    def __init__(
        self,
        *,
        webhook_secret: str,
        outbound_url: str | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._webhook_secret = webhook_secret
        self._outbound_url = outbound_url
        self._timeout_seconds = timeout_seconds

    def verify_webhook(self, headers: dict[str, str], raw_body: bytes) -> bool:
        del raw_body  # Shared-secret header check for LangBot local/VPC bridge
        lowered = {k.lower(): v for k, v in headers.items()}
        provided = lowered.get("x-webhook-secret", "")
        if not provided or not self._webhook_secret:
            return False
        return hmac.compare_digest(provided, self._webhook_secret)

    async def parse_inbound(
        self,
        payload: dict[str, Any],
        *,
        default_tenant_id: str,
    ) -> ChannelMessage:
        raw_platform = str(payload.get("platform", "qq")).lower()
        try:
            platform = ChannelPlatform(raw_platform)
        except ValueError as exc:
            raise ValidationError(
                f"Unsupported channel platform '{raw_platform}'",
                details={"platform": raw_platform},
            ) from exc

        message_id = str(payload.get("message_id") or payload.get("event_id") or "").strip()
        conversation_id = str(
            payload.get("conversation_id")
            or payload.get("group_id")
            or payload.get("sender_id")
            or ""
        ).strip()
        sender_id = str(payload.get("sender_id") or payload.get("user_id") or "").strip()

        if not message_id or not conversation_id or not sender_id:
            raise ValidationError(
                "LangBot payload missing required fields: message_id, conversation_id, sender_id"
            )

        media = payload.get("media_urls") or []
        if not isinstance(media, list):
            media = [str(media)]

        return ChannelMessage(
            tenant_id=str(payload.get("tenant_id") or default_tenant_id),
            platform=platform,
            adapter_name=self.adapter_name,
            external_message_id=message_id,
            conversation_id=conversation_id,
            external_user_id=sender_id,
            external_union_id=payload.get("union_id"),
            sender_name=payload.get("sender_name"),
            is_group=bool(payload.get("is_group", False)),
            is_from_human_agent=bool(payload.get("is_from_human_agent", False)),
            text=str(payload.get("text") or ""),
            media_urls=[str(u) for u in media],
            raw_payload=payload,
        )

    async def send_reply(self, reply: ChannelReply) -> ChannelDeliveryReceipt:
        if not self._outbound_url:
            return ChannelDeliveryReceipt(
                accepted=True,
                adapter_name=self.adapter_name,
                external_message_id=f"dryrun:{reply.conversation_id}",
            )

        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            resp = await client.post(
                self._outbound_url,
                headers={"X-Webhook-Secret": self._webhook_secret},
                json={
                    "tenant_id": reply.tenant_id,
                    "platform": reply.platform.value,
                    "conversation_id": reply.conversation_id,
                    "recipient_external_id": reply.recipient_external_id,
                    "text": reply.text,
                    "media_urls": reply.media_urls,
                    "reply_to_message_id": reply.reply_to_message_id,
                    "metadata": reply.metadata,
                },
            )
            if resp.is_success:
                data = resp.json() if resp.content else {}
                return ChannelDeliveryReceipt(
                    accepted=True,
                    adapter_name=self.adapter_name,
                    external_message_id=data.get("message_id"),
                )
            return ChannelDeliveryReceipt(
                accepted=False,
                adapter_name=self.adapter_name,
                error=f"HTTP {resp.status_code}: {resp.text[:200]}",
            )

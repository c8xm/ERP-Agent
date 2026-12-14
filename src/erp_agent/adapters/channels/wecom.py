"""WeCom (企业微信 / 微信客服) inbound & outbound channel adapter.

Demonstrates zero-refactor omnichannel extensibility over `BaseChannelAdapter`.
"""

from __future__ import annotations

import hashlib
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


def compute_wecom_signature(token: str, timestamp: str, nonce: str, payload_part: str = "") -> str:
    """Compute standard WeCom callback SHA1 signature."""
    parts = [token, timestamp, nonce]
    if payload_part:
        parts.append(payload_part)
    parts.sort()
    return hashlib.sha1("".join(parts).encode("utf-8")).hexdigest()


class WeComChannelAdapter(BaseChannelAdapter):
    adapter_name = "wecom"
    platform = ChannelPlatform.WECOM
    capabilities = ChannelCapabilities(
        supports_images=True,
        supports_files=True,
        supports_group_chat=True,
        supports_quote_reply=False,
        supports_human_takeover_signal=True,
    )

    def __init__(
        self,
        *,
        callback_token: str,
        access_token: str | None = None,
        api_base_url: str = "https://qyapi.weixin.qq.com",
        timeout_seconds: float = 10.0,
    ) -> None:
        self._callback_token = callback_token
        self._access_token = access_token
        self._api_base_url = api_base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds

    def verify_webhook(self, headers: dict[str, str], raw_body: bytes) -> bool:
        lowered = {k.lower(): v for k, v in headers.items()}
        signature = lowered.get("x-wecom-signature", "")
        timestamp = lowered.get("x-wecom-timestamp", "")
        nonce = lowered.get("x-wecom-nonce", "")
        if not (signature and timestamp and nonce and self._callback_token):
            return False

        body_str = raw_body.decode("utf-8", errors="ignore").strip()
        expected_with_body = compute_wecom_signature(
            self._callback_token, timestamp, nonce, body_str
        )
        expected_no_body = compute_wecom_signature(self._callback_token, timestamp, nonce)
        return hmac.compare_digest(signature, expected_with_body) or hmac.compare_digest(
            signature, expected_no_body
        )

    async def parse_inbound(
        self,
        payload: dict[str, Any],
        *,
        default_tenant_id: str,
    ) -> ChannelMessage:
        msg_id = str(payload.get("MsgId") or payload.get("msgid") or "").strip()
        sender = str(
            payload.get("ExternalUserID")
            or payload.get("FromUserName")
            or payload.get("external_userid")
            or ""
        ).strip()
        conversation = str(
            payload.get("ChatId")
            or payload.get("OpenKfId")
            or payload.get("conversation_id")
            or sender
        ).strip()
        if not msg_id or not sender or not conversation:
            raise ValidationError(
                "WeCom payload missing required fields: MsgId, FromUserName/ExternalUserID."
            )

        media = payload.get("MediaUrls") or payload.get("media_urls") or []
        if not isinstance(media, list):
            media = [str(media)]

        return ChannelMessage(
            tenant_id=str(payload.get("TenantId") or payload.get("tenant_id") or default_tenant_id),
            platform=ChannelPlatform.WECOM,
            adapter_name=self.adapter_name,
            external_message_id=msg_id,
            conversation_id=conversation,
            external_user_id=sender,
            external_union_id=payload.get("UnionId") or payload.get("union_id"),
            sender_name=payload.get("SenderName") or payload.get("sender_name"),
            is_group=bool(payload.get("ChatId") or payload.get("is_group", False)),
            is_from_human_agent=bool(
                payload.get("IsHumanAgent") or payload.get("is_from_human_agent", False)
            ),
            text=str(payload.get("Content") or payload.get("text") or ""),
            media_urls=[str(u) for u in media],
            raw_payload=payload,
        )

    async def send_reply(self, reply: ChannelReply) -> ChannelDeliveryReceipt:
        if not self._access_token:
            return ChannelDeliveryReceipt(
                accepted=True,
                adapter_name=self.adapter_name,
                external_message_id=f"wecom-dryrun:{reply.conversation_id}",
            )

        url = f"{self._api_base_url}/cgi-bin/kf/send_msg"
        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            resp = await client.post(
                url,
                params={"access_token": self._access_token},
                json={
                    "touser": reply.recipient_external_id,
                    "open_kfid": reply.conversation_id,
                    "msgtype": "text",
                    "text": {"content": reply.text},
                },
            )
            if resp.is_success:
                data = resp.json()
                if data.get("errcode", 0) == 0:
                    return ChannelDeliveryReceipt(
                        accepted=True,
                        adapter_name=self.adapter_name,
                        external_message_id=str(data.get("msgid") or ""),
                    )
                return ChannelDeliveryReceipt(
                    accepted=False,
                    adapter_name=self.adapter_name,
                    error=f"WeCom errcode {data.get('errcode')}: {data.get('errmsg')}",
                )
            return ChannelDeliveryReceipt(
                accepted=False,
                adapter_name=self.adapter_name,
                error=f"HTTP {resp.status_code}: {resp.text[:200]}",
            )

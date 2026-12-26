"""Direct OneBot v11 adapter for NapCatQQ (zero-Docker, zero-LangBot QQ integration).

Supports:
- Standard OneBot v11 HTTP POST webhook events (`message`, `message_sent`, `meta_event`)
- Both CQ-code strings and OneBot v11 array message segments (`text`, `image`, `at`)
- Group `@bot` gating (`group_require_at=True`) to avoid spamming QQ groups
- Self-echo tracking so the bot's own `message_sent` events do NOT trigger the 30m
  human-takeover silence guard, while genuine human replies DO trigger it immediately
- Outbound replies via `/send_private_msg` and `/send_group_msg`
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections import deque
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

_CQ_IMAGE_RE = re.compile(r"\[CQ:image,[^\]]*url=([^,\]]+)[^\]]*\]")
_CQ_AT_RE = re.compile(r"\[CQ:at,[^\]]*qq=([^,\]]+)[^\]]*\]")
_CQ_ANY_RE = re.compile(r"\[CQ:[^\]]+\]")


class OneBotV11Adapter(BaseChannelAdapter):
    adapter_name = "onebot_v11"
    platform = ChannelPlatform.QQ
    capabilities = ChannelCapabilities(
        supports_images=True,
        supports_files=False,
        supports_group_chat=True,
        supports_quote_reply=True,
        supports_human_takeover_signal=True,
    )

    def __init__(
        self,
        *,
        api_url: str | None = None,
        expected_account: str = "",
        access_token: str | None = None,
        webhook_secret: str = "",
        group_require_at: bool = True,
        timeout_seconds: float = 10.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
        recent_ai_message_ids: deque[str] | None = None,
    ) -> None:
        self._api_url = api_url.rstrip("/") if api_url else None
        self._expected_account = expected_account
        self._access_token = access_token
        self._webhook_secret = webhook_secret
        self._group_require_at = group_require_at
        self._timeout_seconds = timeout_seconds
        self._http_transport = http_transport
        self._recent_ai_message_ids: deque[str] = (
            recent_ai_message_ids if recent_ai_message_ids is not None else deque(maxlen=500)
        )

    def verify_webhook(self, headers: dict[str, str], raw_body: bytes) -> bool:
        # Local single-machine Lite mode allows empty webhook_secret for frictionless setup
        if not self._webhook_secret:
            return True
        lowered = {k.lower(): v for k, v in headers.items()}
        sig = lowered.get("x-signature", "").strip()
        if not sig.startswith("sha1="):
            return False
        provided = sig[5:]
        expected = hmac.new(
            self._webhook_secret.encode("utf-8"),
            raw_body,
            hashlib.sha1,
        ).hexdigest()
        return hmac.compare_digest(provided, expected)

    def should_ignore_event(self, payload: dict[str, Any]) -> tuple[bool, str]:
        """Filter transport events only. Reply eligibility is decided after collection."""
        post_type = str(payload.get("post_type") or "")
        if post_type not in {"message", "message_sent"}:
            return True, f"ignored_post_type:{post_type or 'unknown'}"

        msg_id = str(payload.get("message_id") or "")
        if post_type == "message_sent" and msg_id and msg_id in self._recent_ai_message_ids:
            return True, "ignored_ai_self_echo"

        return False, "process"

    async def parse_inbound(
        self,
        payload: dict[str, Any],
        *,
        default_tenant_id: str,
    ) -> ChannelMessage:
        post_type = str(payload.get("post_type") or "")
        if post_type not in {"message", "message_sent"}:
            raise ValidationError(f"Unsupported OneBot v11 post_type '{post_type}'.")

        is_human_takeover = post_type == "message_sent"
        msg_type = str(payload.get("message_type") or "private")
        is_group = msg_type == "group"

        msg_id = str(payload.get("message_id") or "").strip()
        user_id = str(payload.get("user_id") or "").strip()
        target_id = str(payload.get("target_id") or user_id).strip()
        group_id = str(payload.get("group_id") or "").strip()

        if is_group:
            if not group_id:
                raise ValidationError("OneBot v11 group message missing group_id.")
            conversation_id = f"group:{group_id}"
        else:
            peer_id = target_id if is_human_takeover else user_id
            if not peer_id:
                raise ValidationError("OneBot v11 private message missing user_id/target_id.")
            conversation_id = f"private:{peer_id}"

        if not msg_id:
            raise ValidationError("OneBot v11 event missing message_id.")

        text, media_urls = self._extract_text_and_media(payload)
        sender_obj = payload.get("sender") or {}
        sender_name = None
        if isinstance(sender_obj, dict):
            sender_name = sender_obj.get("card") or sender_obj.get("nickname")

        return ChannelMessage(
            tenant_id=default_tenant_id,
            platform=ChannelPlatform.QQ,
            adapter_name=self.adapter_name,
            external_message_id=msg_id,
            conversation_id=conversation_id,
            external_user_id=user_id or target_id,
            sender_name=str(sender_name) if sender_name else None,
            is_group=is_group,
            is_from_human_agent=is_human_takeover,
            text=text,
            media_urls=media_urls,
            raw_payload=payload,
        )

    async def send_reply(self, reply: ChannelReply) -> ChannelDeliveryReceipt:
        if not self._api_url:
            dry_id = f"onebot-dryrun:{reply.conversation_id}"
            self._recent_ai_message_ids.append(dry_id)
            return ChannelDeliveryReceipt(
                accepted=True,
                adapter_name=self.adapter_name,
                external_message_id=dry_id,
            )

        headers: dict[str, str] = {}
        if self._access_token:
            headers["Authorization"] = f"Bearer {self._access_token}"

        if reply.conversation_id.startswith("group:"):
            group_id_str = reply.conversation_id.split(":", 1)[1]
            endpoint = f"{self._api_url}/send_group_msg"
            body: dict[str, Any] = {
                "group_id": int(group_id_str),
                "message": reply.text,
            }
        else:
            peer_str = (
                reply.conversation_id.split(":", 1)[1]
                if reply.conversation_id.startswith("private:")
                else reply.recipient_external_id
            )
            endpoint = f"{self._api_url}/send_private_msg"
            body = {
                "user_id": int(peer_str),
                "message": reply.text,
            }

        async with httpx.AsyncClient(
            timeout=self._timeout_seconds,
            transport=self._http_transport,
            trust_env=False,
        ) as client:
            if self._expected_account:
                check = await client.post(
                    f"{self._api_url}/get_login_info", headers=headers, json={}
                )
                info = check.json() if check.is_success else None
                if (
                    not isinstance(info, dict)
                    or info.get("retcode") != 0
                    or not isinstance(info.get("data"), dict)
                    or str(info["data"].get("user_id")) != self._expected_account
                ):
                    return ChannelDeliveryReceipt(
                        accepted=False,
                        adapter_name=self.adapter_name,
                        error="Account verification failed",
                    )
                body["auto_escape"] = True
            resp = await client.post(endpoint, headers=headers, json=body)
            if resp.is_success:
                data = resp.json() if resp.content else {}
                if data.get("retcode", 0) == 0:
                    sent_id = str((data.get("data") or {}).get("message_id") or "")
                    if sent_id:
                        self._recent_ai_message_ids.append(sent_id)
                    return ChannelDeliveryReceipt(
                        accepted=True,
                        adapter_name=self.adapter_name,
                        external_message_id=sent_id or None,
                    )
                return ChannelDeliveryReceipt(
                    accepted=False,
                    adapter_name=self.adapter_name,
                    error=f"OneBot retcode {data.get('retcode')}: {data.get('message')}",
                )
            return ChannelDeliveryReceipt(
                accepted=False,
                adapter_name=self.adapter_name,
                error=f"HTTP {resp.status_code}: {resp.text[:200]}",
            )

    @staticmethod
    def _is_bot_mentioned(payload: dict[str, Any], self_id: str) -> bool:
        message = payload.get("message")
        if isinstance(message, list):
            for seg in message:
                if (
                    isinstance(seg, dict)
                    and seg.get("type") == "at"
                    and str((seg.get("data") or {}).get("qq") or "") == self_id
                ):
                    return True
        raw = str(payload.get("raw_message") or (message if isinstance(message, str) else ""))
        return self_id in _CQ_AT_RE.findall(raw)

    @staticmethod
    def _extract_text_and_media(payload: dict[str, Any]) -> tuple[str, list[str]]:
        message = payload.get("message")
        texts: list[str] = []
        media: list[str] = []

        if isinstance(message, list):
            for seg in message:
                if not isinstance(seg, dict):
                    continue
                seg_type = seg.get("type")
                data = seg.get("data") or {}
                if seg_type == "text":
                    t = str(data.get("text") or "").strip()
                    if t:
                        texts.append(t)
                elif seg_type == "image":
                    url = str(data.get("url") or data.get("file") or "").strip()
                    if url:
                        media.append(url)
            return " ".join(texts).strip(), media

        raw = str(payload.get("raw_message") or message or "")
        media = [m.strip() for m in _CQ_IMAGE_RE.findall(raw) if m.strip()]
        cleaned = _CQ_ANY_RE.sub("", raw).strip()
        return cleaned, media

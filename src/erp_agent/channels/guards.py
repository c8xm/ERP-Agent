"""Omnichannel 2.5s message debouncer and 30-minute human takeover auto-silence guard."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from erp_agent.ports.channel import ChannelMessage


def _silence_key(tenant_id: str, platform: str, conversation_id: str) -> str:
    return f"erp:silence:{tenant_id}:{platform.lower()}:{conversation_id}"


class HumanTakeoverGuard:
    """Suppresses AI auto-replies for 30 minutes (1800s) whenever a human agent speaks.

    Uses Redis TTL when a Redis async client is provided, falling back to an
    in-memory monotonic clock map for single-node dev and tests.
    """

    def __init__(
        self,
        *,
        default_ttl_seconds: int = 1800,
        redis_client: Any | None = None,
    ) -> None:
        self._default_ttl = default_ttl_seconds
        self._redis = redis_client
        self._memory: dict[str, float] = {}

    async def activate_silence(
        self,
        tenant_id: str,
        platform: str,
        conversation_id: str,
        *,
        ttl_seconds: int | None = None,
    ) -> int:
        ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl
        key = _silence_key(tenant_id, platform, conversation_id)
        if self._redis is not None:
            await self._redis.setex(key, ttl, "1")
        else:
            self._memory[key] = time.monotonic() + ttl
        return ttl

    async def is_silenced(
        self,
        tenant_id: str,
        platform: str,
        conversation_id: str,
    ) -> tuple[bool, int]:
        key = _silence_key(tenant_id, platform, conversation_id)
        if self._redis is not None:
            remaining = int(await self._redis.ttl(key))
            if remaining > 0:
                return True, remaining
            return False, 0

        deadline = self._memory.get(key)
        if deadline is None:
            return False, 0
        remaining_f = deadline - time.monotonic()
        if remaining_f <= 0:
            self._memory.pop(key, None)
            return False, 0
        return True, max(1, int(remaining_f))

    async def release_silence(
        self,
        tenant_id: str,
        platform: str,
        conversation_id: str,
    ) -> None:
        key = _silence_key(tenant_id, platform, conversation_id)
        if self._redis is not None:
            await self._redis.delete(key)
        else:
            self._memory.pop(key, None)


@dataclass
class AggregatedMessage:
    """Multiple rapid user messages merged within the 2.5s debounce window."""

    tenant_id: str
    platform: str
    adapter_name: str
    conversation_id: str
    external_user_id: str
    sender_name: str | None
    is_group: bool
    merged_text: str
    media_urls: list[str] = field(default_factory=list)
    message_ids: list[str] = field(default_factory=list)
    plain: bool = True
    mentioned: bool = False
    event_time: int = 0
    account: str = ""
    friend: bool = False


class MessageDebouncer:
    """Aggregates rapid-fire IM messages over a sliding window (default 2.5s)."""

    def __init__(
        self,
        *,
        debounce_seconds: float = 2.5,
        on_flush: Callable[[AggregatedMessage], Awaitable[Any]],
    ) -> None:
        self._debounce_seconds = debounce_seconds
        self._on_flush = on_flush
        self._buffers: dict[tuple[str, str, str, str], list[ChannelMessage]] = {}
        self._timers: dict[tuple[str, str, str, str], asyncio.Task[None]] = {}
        self._lock = asyncio.Lock()

    async def push(self, msg: ChannelMessage) -> int:
        """Buffer a message and reset the sliding debounce timer; returns buffered count."""
        key = (
            msg.tenant_id,
            msg.platform.value,
            msg.conversation_id,
            msg.external_user_id,
        )
        async with self._lock:
            buf = self._buffers.setdefault(key, [])
            buf.append(msg)
            existing_timer = self._timers.get(key)
            if existing_timer is not None and not existing_timer.done():
                existing_timer.cancel()

            self._timers[key] = asyncio.create_task(self._wait_and_flush(key))
            return len(buf)

    async def _wait_and_flush(self, key: tuple[str, str, str, str]) -> None:
        try:
            await asyncio.sleep(self._debounce_seconds)
        except asyncio.CancelledError:
            return

        async with self._lock:
            msgs = self._buffers.pop(key, [])
            self._timers.pop(key, None)

        if not msgs:
            return

        aggregated = self._merge(msgs)
        await self._on_flush(aggregated)

    async def flush_now(self) -> None:
        """Force-flush all buffered messages immediately (used in graceful shutdown)."""
        async with self._lock:
            keys = list(self._buffers.keys())
            pending_batches: list[list[ChannelMessage]] = []
            for key in keys:
                timer = self._timers.pop(key, None)
                if timer is not None and not timer.done():
                    timer.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await timer
                msgs = self._buffers.pop(key, [])
                if msgs:
                    pending_batches.append(msgs)

        for msgs in pending_batches:
            await self._on_flush(self._merge(msgs))

    @staticmethod
    def _merge(msgs: list[ChannelMessage]) -> AggregatedMessage:
        first = msgs[0]
        last = msgs[-1]
        payload = last.raw_payload
        segments = payload.get("message") or []
        mentions = (
            [
                str((s.get("data") or {}).get("qq"))
                for s in segments
                if isinstance(s, dict) and s.get("type") == "at"
            ]
            if isinstance(segments, list)
            else []
        )
        texts = [m.text.strip() for m in msgs if m.text.strip()]
        media: list[str] = []
        for m in msgs:
            for url in m.media_urls:
                if url not in media:
                    media.append(url)
        return AggregatedMessage(
            tenant_id=first.tenant_id,
            platform=first.platform.value,
            adapter_name=first.adapter_name,
            conversation_id=first.conversation_id,
            external_user_id=first.external_user_id,
            sender_name=last.sender_name or first.sender_name,
            is_group=first.is_group,
            merged_text="\n".join(texts),
            media_urls=media,
            message_ids=[m.external_message_id for m in msgs],
            plain=len(msgs) == 1
            and not payload.get("has_other")
            and isinstance(segments, list)
            and bool(segments)
            and all(isinstance(s, dict) and s.get("type") in ("text", "at") for s in segments)
            and (first.is_group or not mentions),
            mentioned=bool(payload.get("self_id")) and mentions == [str(payload["self_id"])],
            event_time=payload.get("time") if type(payload.get("time")) is int else 0,
            account=str(payload.get("self_id") or ""),
            friend=payload.get("sub_type") == "friend",
        )

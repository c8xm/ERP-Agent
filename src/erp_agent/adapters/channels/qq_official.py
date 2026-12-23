"""Official QQ bot. Only gateway dispatches are accepted, never unsigned webhooks."""

import asyncio
import json
import logging
import re
import time
from datetime import datetime

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.channels.ingestion import ingest
from erp_agent.channels.orchestrator import ChannelOrchestrator
from erp_agent.core.config import Settings
from erp_agent.db.session import get_session_factory
from erp_agent.ports.channel import (
    BaseChannelAdapter,
    ChannelDeliveryReceipt,
    ChannelMessage,
    ChannelPlatform,
    ChannelReply,
)

TYPES = {"GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE", "C2C_MESSAGE_CREATE"}


class OfficialQQ(BaseChannelAdapter):
    adapter_name = "qq_official"
    platform = ChannelPlatform.QQ

    def __init__(self, cfg: Settings, client: httpx.AsyncClient):
        self.cfg = cfg
        self.client = client
        self.auth = ""
        self.expiry = 0.0
        self.lock = asyncio.Lock()

    def verify_webhook(self, headers, raw_body):
        return False

    async def authorization(self):
        async with self.lock:
            if time.monotonic() >= self.expiry:
                res = await self.client.post(
                    "/app/getAppAccessToken",
                    json={"appId": self.cfg.qq_app_id, "clientSecret": self.cfg.qq_app_secret},
                )
                res.raise_for_status()
                data = res.json()
                self.auth = "QQBot " + data["access_token"]
                self.expiry = time.monotonic() + max(1, int(data["expires_in"]) - 60)
            return self.auth

    async def parse_inbound(self, payload, *, default_tenant_id) -> ChannelMessage:
        event = payload["t"]
        if event not in TYPES:
            raise ValueError("Unsupported event")
        data = payload["d"]
        author = data["author"]
        group = event != "C2C_MESSAGE_CREATE"
        sender = author.get("member_openid" if group else "user_openid") or author["id"]
        peer = data["group_openid"] if group else sender
        account = self.cfg.qq_app_id
        targets = set()
        if event == "GROUP_AT_MESSAGE_CREATE":
            targets.add(account)
        for mention in data.get("mentions") or []:
            if mention.get("scope") == "all":
                continue
            if mention.get("is_you"):
                targets.add(account)
            elif mention.get("member_openid"):
                targets.add(mention["member_openid"])
        parts = [{"type": "at", "data": {"qq": v}} for v in targets]
        ref = (data.get("message_reference") or {}).get("message_id")
        if ref:
            parts.append({"type": "reply", "data": {"id": ref}})
        raw = {
            "self_id": account,
            "message": parts,
            "sender": {"role": author.get("member_role"), "bot": author.get("bot")},
        }
        if data.get("timestamp"):
            raw["time"] = datetime.fromisoformat(data["timestamp"]).timestamp()
        return ChannelMessage(
            tenant_id=default_tenant_id,
            adapter_name=self.adapter_name,
            platform=self.platform,
            external_message_id=data["id"],
            external_user_id=sender,
            conversation_id=("group:" if group else "private:") + peer,
            is_group=group,
            text=re.sub(r"<@[^>]+>", "", data.get("content") or "").strip(),
            raw_payload=raw,
        )

    async def send_reply(self, reply: ChannelReply) -> ChannelDeliveryReceipt:
        kind, _, peer = reply.conversation_id.partition(":")
        if not reply.reply_to_message_id or not peer.isalnum():
            raise ValueError("Passive reply requires destination and source message")
        scope = "groups" if kind == "group" else "users"
        res = await self.client.post(
            f"/v2/{scope}/{peer}/messages",
            headers={"Authorization": await self.authorization()},
            json={
                "msg_id": reply.reply_to_message_id,
                "msg_seq": 1,
                "msg_type": 0,
                "content": reply.text,
            },
        )
        res.raise_for_status()
        ref = res.json().get("id")
        return ChannelDeliveryReceipt(
            accepted=bool(ref), adapter_name=self.adapter_name, external_message_id=ref
        )


async def run_gateway(cfg: Settings):
    from erp_agent.api.v1.connectors import shared_silence_guard

    factory = get_session_factory()
    async with httpx.AsyncClient(base_url="https://api.bot.qq.com", timeout=12) as client:
        adapter = OfficialQQ(cfg, client)
        handler = ChannelOrchestrator(
            silence_guard=shared_silence_guard,
            session_factory=factory,
            adapter_resolver=lambda _: adapter,
            debounce_seconds=cfg.channel_debounce_seconds,
            erp_factory=lambda db: BuiltInERPConnector(session=db),
        )
        session_id = seq = None
        delay = 2
        while True:
            try:
                auth = await adapter.authorization()
                async with connect("wss://api.bot.qq.com/websocket/") as socket:
                    hello = json.loads(await asyncio.wait_for(socket.recv(), 20))
                    interval = hello["d"]["heartbeat_interval"] / 1000
                    if session_id and seq is not None:
                        login = {
                            "op": 6,
                            "d": {"token": auth, "session_id": session_id, "seq": seq},
                        }
                    else:
                        login = {
                            "op": 2,
                            "d": {
                                "token": auth,
                                "intents": 1 << 25,
                                "shard": [0, 1],
                                "properties": {
                                    "$os": "windows",
                                    "$browser": "erp",
                                    "$device": "erp",
                                },
                            },
                        }
                    await socket.send(json.dumps(login))
                    deadline = time.monotonic() + interval
                    waiting = False
                    while True:
                        if time.monotonic() >= deadline:
                            if waiting:
                                raise TimeoutError
                            await socket.send(json.dumps({"op": 1, "d": seq}))
                            deadline = time.monotonic() + interval
                            waiting = True
                        try:
                            event = json.loads(
                                await asyncio.wait_for(
                                    socket.recv(), max(0.01, deadline - time.monotonic())
                                )
                            )
                        except TimeoutError:
                            continue
                        if event["op"] == 11:
                            waiting = False
                        if event["op"] in (7, 9):
                            if event["op"] == 9:
                                session_id = seq = None
                            break
                        if event.get("t") == "READY":
                            session_id = event["d"]["session_id"]
                            delay = 2
                        if event.get("t") in TYPES:
                            msg = await adapter.parse_inbound(
                                event, default_tenant_id=cfg.default_tenant_id
                            )
                            async with factory() as db:
                                reason = await ingest(db, msg, cfg)
                            if not reason:
                                await handler.handle_inbound(msg)
                        if event.get("s") is not None:
                            seq = event["s"]
            except ConnectionClosed as exc:
                if exc.rcvd and exc.rcvd.code in {4914, 4915}:
                    logging.error("QQ gateway disabled by platform")
                    return
            except Exception as exc:
                logging.warning("QQ gateway unavailable: %s", type(exc).__name__)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 120)

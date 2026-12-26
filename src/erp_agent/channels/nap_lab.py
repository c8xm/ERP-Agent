"""Receive-only trial with an explicit account and message scope."""

import re
from dataclasses import dataclass

from erp_agent.adapters.channels.onebot_v11 import OneBotV11Adapter
from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.channels.approved_reply import plan
from erp_agent.channels.guards import HumanTakeoverGuard
from erp_agent.channels.ingestion import ids, ingest, references
from erp_agent.channels.orchestrator import ChannelOrchestrator
from erp_agent.core.config import get_settings
from erp_agent.learning.pipeline import peer_answer

TOPIC = re.compile(
    r"KTR|KTPocket|掌机|固件|升级|更新|屏幕|摇杆|按键|手柄|蓝牙|刷机|系统|版本|黑屏|"
    r"开机|死机|充电|电池|保修|售后|质保|维修|外壳|散热|续航|故障|配件|发货时效|材质|颜色",
    re.I,
)


@dataclass(frozen=True)
class Scope:
    account: str
    mode: str = "test"
    groups: str = ""
    peers: str = ""

    def __post_init__(self):
        if not re.fullmatch(r"[1-9]\d{4,11}", self.account) or self.mode not in (
            "test",
            "allowlist",
            "all",
        ):
            raise ValueError("Invalid trial scope")


def no_delivery(_):
    raise RuntimeError("Receive only")


class Trial:
    def __init__(self, scope, factory, *, friend_test=None):
        self.friend_test = friend_test
        cfg = get_settings()
        if cfg.qq_reply_mode != "draft" or cfg.auto_reply_enabled or not cfg.learning_enabled:
            raise ValueError("Requires draft mode with learning")
        self.scope = scope
        self.factory = factory
        self.adapter = OneBotV11Adapter()
        self.flow = ChannelOrchestrator(
            silence_guard=HumanTakeoverGuard(
                default_ttl_seconds=cfg.human_takeover_silence_seconds
            ),
            debounce_seconds=cfg.channel_debounce_seconds,
            erp_factory=BuiltInERPConnector,
            session_factory=factory,
            adapter_resolver=no_delivery,
            faq_policy=plan,
        )

    async def accept(self, event):
        self.filter_reason = None
        cfg = get_settings()
        scope = self.scope
        kind = event.get("message_type")
        sender = str(event.get("user_id") or "")
        group = str(event.get("group_id") or "")
        if (
            str(event.get("self_id")) != scope.account
            or kind not in ("group", "private")
            or event.get("post_type") != "message"
            or sender == scope.account
            or not re.fullmatch(r"[1-9]\d{4,11}", sender)
            or (kind == "group" and not re.fullmatch(r"[1-9]\d{4,11}", group))
            or (kind == "private" and event.get("sub_type") not in (None, "friend"))
            or not isinstance(event.get("message"), list)
            or (event.get("sender") or {}).get("role") == "bot"
        ):
            if str(event.get("self_id")) != scope.account:
                self.filter_reason = "wrong_account"
            elif sender == scope.account:
                self.filter_reason = "self"
            elif (event.get("sender") or {}).get("role") == "bot":
                self.filter_reason = "bot"
            elif kind == "private" and event.get("sub_type") not in (None, "friend"):
                self.filter_reason = "non_friend"
            else:
                self.filter_reason = "invalid_event"
            return "ignored"
        if scope.mode == "allowlist" and not (
            group in ids(scope.groups) if kind == "group" else sender in ids(scope.peers)
        ):
            return "outside_scope"
        msg = await self.adapter.parse_inbound(event, default_tenant_id=cfg.default_tenant_id)
        if scope.mode == "test":
            if not msg.text.startswith("测试"):
                return "outside_scope"
            msg.text = msg.text[2:].lstrip(" ：:")
        if not msg.text:
            self.filter_reason = "no_text"
            return "ignored"
        if msg.is_group and not cfg.trial_group_analysis:
            quote, mentions = references(event)
            if (
                scope.account not in mentions
                and not TOPIC.search(msg.text)
                and not ((quote or mentions) and peer_answer(msg.text))
                and sender not in ids(cfg.qq_staff_ids) | ids(cfg.qq_self_ids)
            ):
                return "off_topic"
        msg.media_urls = []
        msg.conversation_id = f"lab-{scope.account}-" + msg.conversation_id
        # The local grant applies to this event only. Never change global QQ settings.
        local = cfg.model_copy(update={"qq_allowed_group_ids": group, "qq_learn_private": True})
        async with self.factory() as db:
            reason = await ingest(db, msg, local)
        if reason:
            return reason
        if msg.is_group and (cfg.default_tenant_id == "nap-trial" or self.friend_test):
            return "collected"
        if self.friend_test:
            async with self.factory() as db:
                outcome = await self.friend_test.attempt(db, msg, scope.account)
            if outcome:
                return outcome
        return (await self.flow.handle_inbound(msg)).status

"""Explicitly armed, single-use Napuketto loopback test. No arbitrary text transport."""

import asyncio
import json
import re
import subprocess
import time
from pathlib import Path

from erp_agent.channels.delivery_policy import muted
from erp_agent.channels.ingestion import ids
from erp_agent.core.config import get_settings

FAILURES = {
    "scope",
    "account",
    "not_friend",
    "expired",
    "duplicate",
    "lock_failed",
    "rejected",
    "preflight_failed",
    "unknown",
}
RECEIPT = re.compile(r"acknowledged:(-?[1-9][0-9]{0,20})")


def parse_result(value):
    match = RECEIPT.fullmatch(value)
    if match:
        return "acknowledged", match[1]
    return (value if value in FAILURES else "unknown"), None


class FriendTest:
    def __init__(self, lab: Path):
        self.lab = lab
        self.folder = lab / "friend-test"

    def grant(self):
        return json.loads((self.folder / "grant.json").read_text(encoding="utf8"))

    def status(self):
        try:
            grant = self.grant()
            code = grant["code"]
            if not re.fullmatch("[A-Z]{6}", code) or not re.fullmatch(
                r"[1-9]\d{4,11}", grant["peer"]
            ):
                return None
            path = self.folder / (code + ".result")
            state = "armed" if grant["start"] <= time.time() < grant["until"] else "expired"
            if grant.get("mode") == "smart":
                results = {}
                slots = (
                    ("answer1", "answer2", "answer3", "handoff")
                    if grant.get("variants") is True
                    else ("answer", "handoff")
                )
                for kind in slots:
                    marker = self.folder / (code + "-" + kind + ".result")
                    if marker.exists():
                        value = marker.read_text(encoding="utf8")
                        status, ref = parse_result(value)
                        results[kind] = ref or (
                            "sending"
                            if value == "claimed" and time.time() - marker.stat().st_mtime < 45
                            else status
                        )
                return dict(
                    state="smart"
                    if state == "armed"
                    and len(results) < len(slots)
                    and not (grant.get("context") and "handoff" in results)
                    else "ended",
                    context=bool(grant.get("context")),
                    variants=grant.get("variants") is True,
                    results=results,
                    peer=grant["peer"][-4:],
                    until=grant["until"],
                )
            receipt = None
            if path.exists():
                state = path.read_text(encoding="utf8")
                if state not in {"acknowledged", "claimed"}:
                    state, receipt = parse_result(state)
                if state == "claimed" and time.time() - path.stat().st_mtime > 30:
                    state = "unknown"
            return dict(
                state=state, peer=grant["peer"][-4:], until=int(grant["until"]), receipt=receipt
            )
        except (TypeError, ValueError, KeyError, OSError):
            return None

    def dispatch(self, code, action="ack", document="-"):
        try:
            result = subprocess.run(
                [
                    "docker.exe",
                    "--context",
                    "desktop-linux",
                    "compose",
                    "exec",
                    "-T",
                    "--user",
                    "node",
                    "nap",
                    "node",
                    "/friend.cjs",
                    action,
                    code,
                    document,
                ],
                cwd=self.lab,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=24,
                check=False,
            )
            value = result.stdout.decode("ascii", errors="replace").strip()
            state, receipt = parse_result(value)
            if receipt:
                return value if result.returncode == 0 else "unknown"
            return state
        except (OSError, subprocess.SubprocessError):
            pass
        return "unknown"

    async def attempt(self, db, msg, account):
        cfg = get_settings()
        event = msg.raw_payload
        if (
            msg.tenant_id != "nap-trial"
            or msg.is_group
            or msg.is_from_human_agent
            or cfg.qq_reply_mode != "draft"
            or cfg.auto_reply_enabled
            or event.get("post_type") != "message"
            or event.get("message_type") != "private"
            or event.get("sub_type") not in (None, "friend")
            or event.get("has_other") is not False
            or event.get("group_id")
            or str(event.get("self_id")) != account
            or str(event.get("user_id")) != msg.external_user_id
            or not re.fullmatch(r"[1-9]\d{4,11}", msg.external_user_id)
            or msg.external_user_id == account
            or msg.conversation_id != f"lab-{account}-private:{msg.external_user_id}"
            or any(
                msg.external_user_id in ids(x)
                for x in (cfg.qq_internal_ids, cfg.qq_staff_ids, cfg.qq_self_ids, cfg.qq_system_ids)
            )
        ):
            return None
        try:
            grant = self.grant()
            code = grant["code"]
            start, until = grant["start"], grant["until"]
            now = int(time.time())
            sent = event.get("time")
            parts = event.get("message")
            if (
                grant["account"] == account
                and grant["peer"] == msg.external_user_id
                and len(parts) == 1
            ):
                old = re.fullmatch(r"测试([A-Z]{6})", parts[0]["data"].get("text", "").strip())
                if old and old[1] != code and (self.folder / (old[1] + ".result")).exists():
                    return "test_retired"
            if (
                grant["account"] != account
                or grant["peer"] != msg.external_user_id
                or not re.fullmatch("[A-Z]{6}", code)
                or type(sent) is not int
                or not start <= sent <= now < until
                or now - sent > 30
                or until - start > 1800
                or len(parts) != 1
                or parts[0]["type"] != "text"
            ):
                return None
            text = parts[0]["data"]["text"].strip()
            if grant.get("mode") == "smart":
                from erp_agent.channels.smart_friend import respond

                prefix = "测试" + code + " "
                if text.startswith(prefix):
                    question = text[len(prefix) :].strip()
                elif grant.get("context") and not text.startswith("测试"):
                    question = text
                else:
                    return None
                if not question:
                    return None
                if await muted(db, msg):
                    return "silenced"
                return await respond(
                    self, db, msg, grant, question, prefixed=text.startswith(prefix)
                )
            if text != "测试" + code:
                return None
            if await muted(db, msg):
                return "silenced"
            path = self.folder / (code + ".result")
            try:
                with path.open("x", encoding="utf8") as f:
                    f.write("claimed")
            except FileExistsError:
                return "test_duplicate"
            result = await asyncio.to_thread(self.dispatch, code)
            path.write_text(result, encoding="utf8")
            return "test_" + parse_result(result)[0]
        except (ValueError, KeyError, TypeError, OSError, AttributeError):
            return None

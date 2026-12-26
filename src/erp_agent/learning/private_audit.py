"""Bounded reconciliation of the verified friend's received texts. Never replay live events."""

import asyncio
import json
import re
import subprocess
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from erp_agent.channels.ingestion import token
from erp_agent.db.models import ConversationTurn, RawMessage, ReplyDraft, TrialMessageRef
from erp_agent.db.session import get_session_factory
from erp_agent.learning.fault_worker import history
from erp_agent.learning.group_triage import TENANT, safe_line
from erp_agent.learning.nap_history import allowed, decode


def scope_ok(scope, cfg, g, now):
    return (
        cfg.default_tenant_id == TENANT
        and cfg.learning_enabled
        and cfg.qq_reply_mode == "draft"
        and not cfg.auto_reply_enabled
        and g.get("mode") == "smart"
        and g.get("account") == scope.account
        and re.fullmatch("[A-Z]{6}", g.get("code", ""))
        and allowed(scope, cfg, "private", g["peer"])
        and type(g["start"]) is int
        and type(g["until"]) is int
        and 0 < g["until"] - g["start"] <= 1800
        and g["start"] <= now <= g["until"] + 900
    )


def boot_events(folder, g):
    # Keep other users' text inside the container. Return only matching private lines.
    code = r"""
const fs=require('node:fs')
const g=JSON.parse(fs.readFileSync('/friend-test/grant.json','utf8'))
if(!/^\d{5,12}$/.test(g.account)||!/^\d{5,12}$/.test(g.peer)||
   g.code!==process.argv[1])throw Error('scope')
const input=fs.createReadStream('/app/.napuketto/'+g.account+'/napuketto-boot.log')
const lines=require('node:readline').createInterface({input})
const prefix='接收 <- 私聊 [用户'+g.peer+']： '
lines.on('line',line=>{
 const time=Math.floor(Date.parse(line.slice(1,25))/1000)
 if(time>=g.start && time<g.until && line.slice(27).startsWith(prefix)){
  const text=line.slice(27+prefix.length)
  if(text.length<=600 && !/\[[a-z]+\]/i.test(text))console.log(JSON.stringify({time,text}))
 }
})
"""
    res = subprocess.run(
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
            "-e",
            code,
            g["code"],
        ],
        cwd=folder,
        capture_output=True,
        timeout=15,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return [json.loads(line) for line in res.stdout.splitlines()]


async def reconcile(db, cfg, scope, g, events, logs, now):
    if not scope_ok(scope, cfg, g, now):
        raise ValueError("invalid scope")
    peer = g["peer"]
    cid = f"lab-{scope.account}-private:{peer}"
    key = token(cfg, TENANT, "onebot_v11", scope.account, cid)
    who = token(cfg, key, peer)
    since = datetime.fromtimestamp(g["start"], UTC) - timedelta(seconds=5)
    existing = list(
        await db.scalars(
            select(RawMessage).where(
                RawMessage.tenant_id == TENANT,
                RawMessage.conversation_key == key,
                RawMessage.sender_key == who,
                RawMessage.role == "customer",
                RawMessage.sent_at >= since,
            )
        )
    )
    turns = list(
        await db.scalars(
            select(ConversationTurn).where(
                ConversationTurn.tenant_id == TENANT,
                ConversationTurn.conversation_id == cid,
                ConversationTurn.platform == "qq",
                ConversationTurn.external_user_id == peer,
                ConversationTurn.created_at >= since,
            )
        )
    )
    counts = Counter(history=0, boot=0, received=0, recovered=0, seen=0, pending=0)
    candidates = []
    for is_log, items in [(False, events), (True, logs)]:
        for item in items:
            stamp = item.get("time")
            if type(stamp) is not int or not g["start"] <= stamp < min(now + 1, g["until"]):
                continue
            if is_log:
                body = safe_line(item["text"])
                if not body:
                    continue
                item = dict(
                    time=stamp,
                    message_type="private",
                    user_id=peer,
                    message_id=token(cfg, key, "boot", str(stamp), body),
                    message=[dict(type="text", data=dict(text=body))],
                )
            if (
                str(item.get("user_id")) != peer
                or item.get("group_id")
                or str(item.get("self_id", scope.account)) != scope.account
                or item.get("sub_type") not in (None, "friend")
                or item.get("post_type", "message") != "message"
            ):
                continue
            row = decode(scope, cfg, "private", peer, item)
            if not row or row.role != "customer" or row.sender_key != who:
                continue
            counts["boot" if is_log else "history"] += 1
            if is_log and any(
                m and abs(stamp - t) <= 4 and r.body == row.body for t, r, m in candidates
            ):
                continue
            candidates.append((stamp, row, None if is_log else str(item["message_id"])))
    for stamp, row, mid in sorted(candidates, key=lambda x: x[0]):
        counts["received"] += 1
        if now - stamp < 60:
            counts["pending"] += 1
            continue
        alternate = token(cfg, row.id, "v2", who, str(stamp), row.body)
        if any(
            abs(stamp - r.sent_at.replace(tzinfo=UTC).timestamp()) <= (4 if mid is None else 0)
            and (not mid or r.id in (row.id, alternate))
            and safe_line(r.body) == row.body
            for r in existing
        ) or any(
            abs(
                stamp
                - (
                    t.metadata_json.get("event_time")
                    or t.created_at.replace(tzinfo=UTC).timestamp()
                )
            )
            <= (4 if not mid or not t.metadata_json.get("message_ids") else 35)
            and row.body in [safe_line(line) for line in t.user_message.splitlines()]
            and (
                not mid
                or mid in t.metadata_json.get("message_ids", [])
                or (t.metadata_json.get("recovered") and not t.metadata_json.get("message_ids"))
            )
            for t in turns
        ):
            counts["seen"] += 1
            continue
        ref = row.id
        if await db.get(RawMessage, ref):
            row.id = alternate
            if await db.get(RawMessage, row.id):
                counts["seen"] += 1
                continue
        uid = str(UUID(token(cfg, "audit", row.id)[:32]))
        if await db.get(ConversationTurn, uid):
            counts["seen"] += 1
            continue
        db.add(row)
        turn = ConversationTurn(
            id=uid,
            tenant_id=TENANT,
            platform="qq",
            conversation_id=cid,
            external_user_id=peer,
            user_message=row.body,
            created_at=row.sent_at,
            ai_draft="",
            metadata_json=dict(
                adapter="onebot_v11",
                message_ids=[mid] if mid else [],
                event_time=stamp,
                needs_human=True,
                human_reason="私聊历史补采，请先核对是否已回复",
                recovered=True,
                context_start=g["start"],
                draft_source="历史补采 · 仅人工核对",
            ),
        )
        db.add(turn)
        await db.flush()
        if ref != row.id:
            db.add(TrialMessageRef(id=row.id, original=ref))
        db.add(
            ReplyDraft(id=uid, tenant_id=TENANT, adapter="onebot_v11", status="handoff", score=0.0)
        )
        existing.append(row)
        turns.append(turn)
        counts["recovered"] += 1
    counts["total"] = sum(
        1
        for t in turns
        if t.metadata_json.get("recovered") and t.metadata_json.get("context_start") == g["start"]
    )
    await db.commit()
    return dict(counts)


async def audit(cfg, scope, folder):
    path = folder / "friend-test" / "grant.json"
    g = json.loads(path.read_text(encoding="utf8"))
    if not scope_ok(scope, cfg, g, int(time.time())):
        return None
    sources = []
    unavailable = 0
    for reader, arg in [(history, g["peer"]), (boot_events, g)]:
        try:
            sources.append(await asyncio.to_thread(reader, folder, arg))
        except (OSError, subprocess.SubprocessError, ValueError):
            sources.append([])
            unavailable += 1
    if json.loads(path.read_text(encoding="utf8")) != g:
        return None
    now = int(time.time())
    async with get_session_factory()() as db:
        result = await reconcile(db, cfg, scope, g, *sources, now)
    return dict(result, checked=now, unavailable=unavailable)


async def monitor_private(cfg, scope, folder, wake):
    while True:
        try:
            report = await audit(cfg, scope, folder)
            if report:
                path = folder / "private-audit.json"
                temp = path.with_suffix(".tmp")
                temp.write_text(json.dumps(report), encoding="utf8")
                temp.replace(path)
                wake.set()
        except Exception as exc:
            import logging

            logging.warning("Private check deferred (%s)", type(exc).__name__)
        await asyncio.sleep(90)

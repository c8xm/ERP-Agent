"""Replay local evidence without going through the live QQ reply handler."""

import asyncio
import json
import logging
import subprocess
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from erp_agent.channels.ingestion import token
from erp_agent.db.base import utcnow
from erp_agent.db.models import ConversationTurn, FaultTrace, Feedback, RawMessage, ReplyDraft
from erp_agent.db.session import get_session_factory
from erp_agent.learning.fault_cases import analyse, at_utc, trace
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.nap_history import allowed, decode
from erp_agent.llm import OpenAIProvider


def history(folder, peer):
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
            "/history.cjs",
            "read",
        ],
        input=(json.dumps(dict(action="get_friend_msg_history", peer=peer)) + "\n").encode(),
        cwd=folder,
        capture_output=True,
        timeout=40,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    response = json.loads(result.stdout)
    if not isinstance(response.get("data"), list):
        raise ValueError("History unavailable")
    return response["data"]


async def scan(db, cfg, scope, *, folder=None, seen=None, model=None):
    if not (cfg.learning_enabled and cfg.trial_doubao and cfg.default_tenant_id == TENANT):
        return {}
    seen = {} if seen is None else seen
    cutoff = utcnow() - timedelta(days=30)
    counts = Counter()
    rows = (
        await db.execute(
            select(ConversationTurn, ReplyDraft.receipt)
            .outerjoin(ReplyDraft)
            .where(
                ConversationTurn.tenant_id == TENANT,
                ConversationTurn.platform == "qq",
                ConversationTurn.conversation_id.startswith("lab-" + scope.account + "-private:"),
                ConversationTurn.created_at >= cutoff,
            )
            .order_by(ConversationTurn.created_at)
        )
    ).all()
    peers = {}
    turns = {}
    traces = {}
    origins = {}
    receipts = set()
    generated = set()
    latest = {}
    watching = set()

    def add(thread, stamp, text, staff=False, trial=False):
        if at_utc(stamp) < cutoff:
            return
        line = trace(cfg, thread, stamp, text, staff)
        if line:
            if trial:
                line.details["trial"] = True
            traces.setdefault(line.id, line)
            return line

    for turn, receipt in rows:
        peer = turn.external_user_id
        if turn.conversation_id != f"lab-{scope.account}-private:{peer}" or not allowed(
            scope, cfg, "private", peer
        ):
            continue
        thread = token(cfg, TENANT, "onebot_v11", scope.account, turn.conversation_id)
        peers[thread] = peer
        turns[turn.id] = thread
        meta = turn.metadata_json
        latest[thread] = turn.id
        if meta.get("needs_human") and at_utc(turn.created_at) > utcnow() - timedelta(minutes=30):
            watching.add(thread)
        if receipt:
            receipts.add(token(cfg, thread, str(receipt)))
        if turn.ai_draft:
            generated.add((thread, turn.ai_draft.strip()))
        stamp = (
            datetime.fromtimestamp(meta["event_time"], UTC)
            if meta.get("event_time")
            else turn.created_at
        )
        entry = add(thread, stamp, turn.user_message, trial=bool(meta.get("context_start")))
        if entry and entry.details.get("fault") and len(meta.get("message_ids", [])) == 1:
            origins[entry.id] = [token(cfg, thread, str(meta["message_ids"][0]))]
    counts["turns"] = len(turns)
    if turns:
        feedback = await db.scalars(
            select(Feedback).where(
                Feedback.tenant_id == TENANT,
                Feedback.turn_id.in_(turns),
                Feedback.created_at >= cutoff,
            )
        )
        for f in feedback:
            thread = turns[f.turn_id]
            if f.correction != f.original and (thread, f.correction.strip()) not in generated:
                add(thread, f.created_at, f.correction, True)
    raw = await db.scalars(
        select(RawMessage).where(
            RawMessage.tenant_id == TENANT,
            RawMessage.expires_at > utcnow(),
            RawMessage.sent_at >= cutoff,
            RawMessage.role == "customer",
        )
    )
    for line in raw:
        thread = line.conversation_key
        if thread in peers and line.sender_key == token(cfg, thread, peers[thread]):
            counts["local_private"] += 1
            add(thread, line.sent_at, line.body, trial=line.body.startswith("测试"))
    await db.commit()
    if folder:
        # Only inspect recent private conversations already bound to this account.
        due = [t for t in peers if seen.get(t, (None, None))[0] != latest[t]]
        due.extend(
            t for t in watching if t not in due and utcnow() - seen[t][1] >= timedelta(seconds=90)
        )
        due.sort(key=lambda t: seen.get(t, (None, cutoff))[1])
        for thread in due[:5]:
            peer = peers[thread]
            try:
                messages = await asyncio.to_thread(history, folder, peer)
                for event in messages:
                    line = decode(scope, cfg, "private", peer, event)
                    if not line or line.conversation_key != thread:
                        continue
                    counts["history"] += 1
                    if line.role == "staff" and (
                        line.id in receipts or (thread, line.body) in generated
                    ):
                        continue
                    add(thread, line.sent_at, line.body, line.role == "staff")
                seen[thread] = (latest[thread], utcnow())
            except (
                ValueError,
                KeyError,
                TypeError,
                OverflowError,
                OSError,
                subprocess.SubprocessError,
            ):
                counts["history_unavailable"] += 1
                seen[thread] = (None, utcnow())
    await db.execute(
        delete(FaultTrace).where(FaultTrace.tenant_id == TENANT, FaultTrace.at < cutoff)
    )
    known = set(await db.scalars(select(FaultTrace.id).where(FaultTrace.tenant_id == TENANT)))
    db.add_all([row for key, row in traces.items() if key not in known])
    await db.commit()
    counts["evidence"] = len(traces)
    counts.update(await analyse(db, model or OpenAIProvider(db, cfg), peers, origins))
    return dict(counts)


async def monitor(cfg, scope, folder):
    seen = {}
    while True:
        try:
            async with get_session_factory()() as db:
                result = await scan(db, cfg, scope, folder=folder, seen=seen)
                (folder / "case-status.json").write_text(
                    json.dumps(dict(result, checked=utcnow().isoformat())), encoding="utf8"
                )
        except Exception as exc:
            logging.warning("Fault review deferred (%s)", type(exc).__name__)
        await asyncio.sleep(45)

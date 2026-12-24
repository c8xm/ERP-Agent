"""Offline learning only. No channel orchestration, drafts or outgoing actions."""

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from erp_agent.channels.ingestion import ids, references, token
from erp_agent.db.base import utcnow
from erp_agent.db.models import GroupInsight, RawMessage
from erp_agent.learning.group_triage import TENANT, safe_line
from erp_agent.learning.pipeline import (
    LearningBatchReport,
    SelfLearningPipeline,
    is_question,
    match,
    reusable,
)


def allowed(scope, cfg, kind, peer):
    if kind not in ("private", "group") or not re.fullmatch(r"[1-9]\d{4,11}", peer):
        return False
    blocked = (
        ids(cfg.qq_internal_ids)
        | ids(cfg.qq_system_ids)
        | ids(cfg.qq_staff_ids)
        | ids(cfg.qq_self_ids)
        | {scope.account}
    )
    if kind == "private" and peer in blocked:
        return False
    return scope.mode == "all" or (
        scope.mode == "allowlist" and peer in ids(scope.groups if kind == "group" else scope.peers)
    )


def decode(scope, cfg, kind, peer, e):
    if not allowed(scope, cfg, kind, peer) or e.get("message_type") != kind:
        return None
    if kind == "group" and str(e.get("group_id")) != peer:
        return None
    profile = e.get("sender") or {}
    sender = str(profile.get("user_id") or e.get("user_id") or "")
    if e.get("user_id") and str(e["user_id"]) != sender:
        return None
    if (
        not re.fullmatch(r"[1-9]\d{4,11}", sender)
        or sender in ids(cfg.qq_internal_ids) | ids(cfg.qq_system_ids)
        or profile.get("bot")
        or profile.get("role") == "bot"
        or not e.get("message_id")
        or (kind == "private" and sender not in (scope.account, peer))
    ):
        return None
    stamp = int(e.get("time") or 0)
    if not 0 < stamp <= utcnow().timestamp() + 60:
        return None
    text = " ".join(
        str(s["data"].get("text") or "").strip() for s in e["message"] if s["type"] == "text"
    )
    body = safe_line(text)
    if not body:
        return None
    key = token(cfg, TENANT, "onebot_v11", scope.account, f"lab-{scope.account}-{kind}:{peer}")
    quote, mentions = references(e)
    if kind == "group":
        role = "group_admin" if profile.get("role") in ("admin", "owner") else "group_peer"
        if sender in ids(cfg.qq_self_ids) | ids(cfg.qq_staff_ids) | {scope.account}:
            role = "group_staff"
    else:
        role = "staff" if sender == scope.account else "customer"
    return RawMessage(
        id=token(cfg, key, str(e["message_id"])),
        tenant_id=TENANT,
        conversation_key=key,
        sender_key=token(cfg, key, sender),
        role=role,
        body=body,
        quote_key=token(cfg, key, quote) if quote else None,
        mentions=[token(cfg, key, m) for m in mentions],
        sent_at=datetime.fromtimestamp(stamp, UTC),
        expires_at=utcnow() + timedelta(days=1),
    )


async def collect(query, scope, cfg, kind, peer, pages):
    if not allowed(scope, cfg, kind, peer):
        return [], 0
    action = "get_group_msg_history" if kind == "group" else "get_friend_msg_history"
    seen = set()
    cursor = "0"
    result = []
    for _ in range(pages):
        batch = await query(action, peer, cursor)
        if not batch:
            break
        fresh = [e for e in batch if e.get("message_id") and e["message_id"] not in seen]
        if not fresh:
            break
        for e in fresh:
            if e["message_id"] in seen:
                continue
            seen.add(e["message_id"])
            row = decode(scope, cfg, kind, peer, e)
            if row:
                result.append(row)
        oldest = min(batch, key=lambda e: (int(e["time"]), int(e.get("message_seq") or 0)))
        anchor = str(oldest.get("message_seq") or oldest["message_id"])
        if anchor in (cursor, "0"):
            break
        cursor = anchor
    return sorted(result, key=lambda r: r.sent_at), len(seen)


async def save_group(db, rows):
    from sqlalchemy.dialects.sqlite import insert

    added = 0
    for r in rows:
        if await db.get(GroupInsight, r.id):
            continue
        duplicate = await db.scalar(
            select(RawMessage.id).where(
                RawMessage.tenant_id == TENANT,
                RawMessage.conversation_key == r.conversation_key,
                RawMessage.sender_key == r.sender_key,
                RawMessage.sent_at == r.sent_at,
                RawMessage.body == r.body,
            )
        )
        if duplicate:
            continue
        values = {k: v for k, v in vars(r).items() if not k.startswith("_")}
        result = await db.execute(
            insert(RawMessage).values(**values).on_conflict_do_nothing(index_elements=["id"])
        )
        added += result.rowcount
    await db.commit()
    return added


async def learn_private(db, rows):
    pipe = SelfLearningPipeline(db)
    report = LearningBatchReport(TENANT)
    questions = []
    for row in rows:
        questions = [
            q
            for q in questions
            if q.conversation_key == row.conversation_key
            and 0
            <= (row.sent_at - q.sent_at).total_seconds()
            <= pipe.cfg.learning_pair_window_seconds
        ]
        if row.role == "customer":
            if is_question(row.body) or len(row.body) >= 5:
                questions.append(row)
            continue
        if row.role != "staff":
            continue
        q, score = match(row, questions)
        if q and reusable(q.body, row.body) and not await db.get(RawMessage, row.id):
            await pipe.candidate(report, q.body, row.body, [q.id, row.id, "历史私聊·本人"], score)
            row.role = "history_done"
            row.body = ""
            row.processed = True
            db.add(row)
            await db.commit()
        questions.clear()
    return report.candidates

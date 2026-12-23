"""Local, operator-selected QQ exports. Never dispatch events or store source transcripts."""

import csv
import io
import json
import re
from collections import deque
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from erp_agent.channels.ingestion import ids, token
from erp_agent.db.models import RawMessage
from erp_agent.learning.pii_redactor import redact_pii
from erp_agent.learning.pipeline import (
    LearningBatchReport,
    SelfLearningPipeline,
    is_question,
    match,
    peer_answer,
)

ROOT = Path(__file__).resolve().parents[3] / "data" / "history"
CHINA = timezone(timedelta(hours=8))
HEADER = re.compile(
    r"(?m)^(\d{4}[-/]\d{1,2}[-/]\d{1,2} +\d{1,2}:\d{2}(?::\d{2})?)[ \t]+"
    r"([^\r\n]*?)[(（<](\d{5,12})[)）>][ \t]*\r?$"
)
NUMBER = re.compile(r"[1-9][0-9]{4,11}")


def timestamp(value):
    value = str(value).strip().replace("/", "-")
    if value.isdigit():
        if len(value) not in (10, 13):
            raise ValueError
        return datetime.fromtimestamp(int(value) / (1000 if len(value) == 13 else 1), UTC)
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        dt = datetime.strptime(
            value, "%Y-%m-%d %H:%M:%S" if value.count(":") == 2 else "%Y-%m-%d %H:%M"
        )
    return (dt if dt.tzinfo else dt.replace(tzinfo=CHINA)).astimezone(UTC)


def decode(path):
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeError:
        return raw.decode("gb18030")


def read_export(path):
    body = decode(path)
    suffix = path.suffix.lower()
    meta = {}
    if suffix == ".txt":
        chunks = HEADER.split(body)
        headers = re.findall(r"(?m)^\d{4}[-/]\d{1,2}[-/]\d{1,2} +\d{1,2}:\d{2}", body)
        if len(chunks) < 5 or len(headers) != (len(chunks) - 1) // 4:
            raise ValueError
        rows = [
            dict(
                time=chunks[i],
                nickname=chunks[i + 1],
                sender=chunks[i + 2],
                text=chunks[i + 3].strip(),
            )
            for i in range(1, len(chunks), 4)
        ]
    elif suffix == ".csv":
        rows = list(csv.DictReader(io.StringIO(body)))
    elif suffix == ".jsonl":
        rows = [json.loads(line) for line in body.splitlines() if line.strip()]
    else:
        obj = json.loads(body)
        if isinstance(obj, dict):
            meta = obj
            rows = obj.get("messages")
        else:
            rows = obj
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError
    return meta, rows


def clean(text):
    text = re.sub(r"\[CQ:[^\]]+\]|@\S+", " ", text)
    text = re.sub(r"(?<!\d)\d{5,}(?!\d)", "[NUMBER]", redact_pii(text).redacted_text)
    return text.strip()


def prepare(path, cfg, tenant, owner):
    meta, rows = read_export(path)
    labels = re.match(r"^(private|group|私聊|群聊)[_-]([1-9]\d{4,11})(?:[_-]|$)", path.stem)
    kind = labels[1] if labels else ""
    peer = labels[2] if labels else ""
    if kind in ("私聊", "群聊"):
        kind = "private" if kind == "私聊" else "group"
    denied = ids(cfg.qq_internal_ids) | ids(cfg.qq_system_ids)
    staff = ids(cfg.qq_staff_ids)
    if not owner or owner in denied or not ids(cfg.qq_internal_ids):
        raise ValueError
    records = []
    for row in rows:

        def get(*names, row=row):
            return next(
                (
                    str(source[name]).strip()
                    for source in (row, meta)
                    for name in names
                    if source.get(name) is not None and str(source[name]).strip()
                ),
                "",
            )

        if get("self_id", "本人QQ") not in ("", owner):
            raise ValueError
        group = get("group_id", "群号")
        mode = get("kind", "message_type") or ("group" if group else kind)
        target = group or get("peer", "peer_id", "会话号") or peer
        if (
            mode not in ("private", "group")
            or not NUMBER.fullmatch(target)
            or (kind and kind != mode)
            or (peer and peer != target)
        ):
            raise ValueError
        sender = get("sender", "sender_id", "user_id", "发送者QQ", "QQ号")
        if (
            not NUMBER.fullmatch(sender)
            or sender in denied
            or get("bot", "is_bot").lower() in {"1", "true", "yes"}
        ):
            continue
        if get("role", "post_type").lower() in {
            "bot",
            "system",
            "ai",
            "assistant",
            "draft",
            "notice",
        } or re.search("QQ游戏中心|QQ安全中心|QQ团队|系统通知|腾讯客服", get("nickname", "昵称")):
            continue
        if mode == "private" and (
            target in denied | staff | {owner} or sender not in (target, owner)
        ):
            continue
        if (
            mode == "group"
            and ids(cfg.qq_allowed_group_ids)
            and target not in ids(cfg.qq_allowed_group_ids)
        ):
            continue
        text = get("text", "raw_message", "内容", "消息内容")
        if not text and isinstance(row.get("message"), str):
            text = row["message"]
        if (
            not text
            or len(text) > 8000
            or re.search(r"\[CQ:(?!reply|at)|\[图片\]|\[语音\]|https?://", text)
        ):
            continue
        body = clean(text)
        if not body:
            continue
        when = timestamp(get("time", "timestamp", "时间", "发送时间"))
        conversation = token(cfg, "history", tenant, owner, mode, target)
        ref = get("message_id", "id") or f"{when.isoformat()}:{sender}:{body}"
        quoted = get("reply_to", "quote_id")
        mentions = set(re.findall(r"\d{5,12}", get("mentions", "at")))
        mentions.update(re.findall(r"\[CQ:at,qq=(\d+)", text))
        if not quoted and (found := re.search(r"\[CQ:reply,id=([^,\]]+)", text)):
            quoted = found[1]
        if sender == owner or sender in staff:
            role = "staff"
        elif mode == "group" and peer_answer(body):
            role = "peer_answer"
        else:
            role = "customer"
        records.append(
            (
                mode,
                RawMessage(
                    id=token(cfg, conversation, ref),
                    conversation_key=conversation,
                    sender_key=token(cfg, conversation, sender),
                    role=role,
                    body=body,
                    sent_at=when,
                    quote_key=token(cfg, conversation, quoted) if quoted else None,
                    mentions=[token(cfg, conversation, x) for x in mentions],
                ),
            )
        )
    return sorted(records, key=lambda item: item[1].sent_at), len(rows)


async def import_history(db, tenant, owner):
    pipeline = SelfLearningPipeline(db)
    cfg = pipeline.cfg
    report = LearningBatchReport(tenant)
    result = dict(files=0, invalid=0, rows=0, eligible=0, candidates=0)
    if not ROOT.is_dir() or ROOT.is_symlink() or ROOT.is_junction() or not cfg.learning_enabled:
        return result
    for path in sorted(ROOT.iterdir()):
        if path.suffix.lower() not in {".txt", ".json", ".jsonl", ".csv"}:
            continue
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
            result["invalid"] += 1
            continue
        try:
            records, total = prepare(path, cfg, tenant, owner)
        except (ValueError, TypeError, OverflowError, OSError, csv.Error, RecursionError):
            result["invalid"] += 1
            continue
        result["files"] += 1
        result["rows"] += total
        result["eligible"] += len(records)
        queues = {}
        for kind, r in records:
            questions = queues.setdefault(r.conversation_key, deque(maxlen=100))
            while (
                questions
                and (r.sent_at - questions[0].sent_at).total_seconds()
                > cfg.learning_pair_window_seconds
            ):
                questions.popleft()
            if r.role == "customer":
                if is_question(r.body) or (kind == "private" and len(r.body) >= 5):
                    questions.append(r)
                continue
            q, score = match(r, list(questions))
            if not q:
                continue
            source = (
                "群友回答"
                if r.role == "peer_answer"
                else ("历史私聊·本人" if kind == "private" else "历史群聊·客服")
            )
            if r.role == "peer_answer":
                score = min(score, 0.55)
            await pipeline.candidate(
                report, q.body, r.body, [source, q.id, r.id], score, local_only=True
            )
            if kind == "private":
                questions.clear()
    await db.commit()
    result["candidates"] = report.candidates
    return result

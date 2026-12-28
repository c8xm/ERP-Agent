"""Incremental trial-only draft enrichment. No channel, publishing or review actions."""

import asyncio
import json
import logging
import re
from datetime import timedelta

from sqlalchemy import select, update

from erp_agent.api.v1.product_gaps import gaps, normalize
from erp_agent.db.base import utcnow
from erp_agent.db.models import GapContext, GapProgress, GroupInsight, ProductCheck, RawMessage
from erp_agent.db.session import get_session_factory
from erp_agent.learning.gap_context import SYSTEM, build
from erp_agent.learning.group_study import TRUST, aware
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.product_focus import BRAND, TOPIC, eligible_pair
from erp_agent.learning.thread_review import clean, prompt
from erp_agent.llm import OpenAIProvider


def models(text):
    return {m[1].lower() for m in BRAND.finditer(text)}


def related(anchor, r, text):
    if r.quote_key and r.quote_key != anchor.id:
        return False
    if r.mentions and anchor.sender_key not in r.mentions:
        return False
    qmodels = models(anchor.body)
    explicit = models(text)
    if qmodels - {"r"} and explicit and qmodels != explicit:
        return False
    if r.quote_key == anchor.id:
        return True
    age = (aware(r.sent_at) - aware(anchor.sent_at)).total_seconds()
    if age < 0:
        return False
    if age <= 900:
        return bool(r.sender_key != anchor.sender_key or explicit)
    # Without a quote, delayed answers require the same specific model AND topic.
    same_topic = set(TOPIC.findall(text)) & set(TOPIC.findall(anchor.body))
    clarification = r.sender_key == anchor.sender_key and not qmodels - {"r"} and explicit - {"r"}
    return bool(same_topic and ((qmodels & explicit) - {"r"} or clarification))


async def bind(db, item, key):
    state = await db.get(GapProgress, key)
    if state:
        return state
    r = await db.get(RawMessage, key)
    if not r or r.tenant_id != TENANT or r.role not in (*TRUST, "customer"):
        return None
    draft = await db.get(GapContext, item["id"])
    state = GapProgress(
        id=key,
        tenant_id=TENANT,
        conversation_key=r.conversation_key,
        sender_key=r.sender_key,
        role=r.role,
        cursor_at=draft.created_at
        if draft and key == item["id"]
        else r.created_at - timedelta(microseconds=1),
    )
    db.add(state)
    if not draft:
        db.add(
            GapContext(
                id=item["id"],
                tenant_id=TENANT,
                model_name="",
                answer="",
                note="等待上下文复核，未确认的字段留空。",
                evidence=[],
            )
        )
    await db.commit()
    return state


async def batch(db, state):
    private = state.role == "customer"
    roles = ["customer", "staff"] if private else list(TRUST)
    rows = (
        await db.execute(
            select(RawMessage, GroupInsight)
            .outerjoin(GroupInsight, GroupInsight.id == RawMessage.id)
            .where(
                RawMessage.tenant_id == TENANT,
                RawMessage.conversation_key == state.conversation_key,
                RawMessage.role.in_(roles),
                RawMessage.expires_at > utcnow(),
                (RawMessage.created_at > state.cursor_at)
                | ((RawMessage.created_at == state.cursor_at) & (RawMessage.id > state.cursor_id)),
            )
            .order_by(RawMessage.created_at, RawMessage.id)
            .limit(32)
        )
    ).all()
    ready = []
    for r, tag in rows:
        if not private and not tag:
            break
        ready.append((r, tag))
    return ready


def proposal(raw, rows, allowed, draft, target):
    data = json.loads(raw.strip().removeprefix("```json").removesuffix("```").strip())
    if not isinstance(data, list) or len(data) != 4:
        raise ValueError("Bad response")
    model, mids, answer, aids = data
    anchor = rows[target - 1][0]
    changes = {}
    for field, value, ids in [("model_name", model, mids), ("answer", answer, aids)]:
        if getattr(draft, field) or not isinstance(value, str) or not clean(value):
            continue
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 5
            or any(type(n) is not int or n not in allowed for n in ids)
        ):
            continue
        evidence = [rows[n - 1] for n in ids]
        if field == "model_name":
            if models(anchor.body) - {"r"} and models(value) != models(anchor.body):
                continue
            # Do not attribute another speaker's device to the customer.
            if not re.fullmatch(
                r"(?i)KT[- ]?(?:R\d+|Pocket)(?: *(?:金属版|天玑版|塑料版))?", value
            ):
                continue
            if any(r.sender_key != anchor.sender_key for r, _ in evidence):
                continue
        else:
            if any(n <= target for n in ids):
                continue
            if any(
                not (r.quote_key == anchor.id or (tag and tag.kind == "A") or r.role == "staff")
                for r, tag in evidence
            ):
                continue
            texts = [clean(r.body) for r, _ in evidence]
            if any(
                not t or "?" in t or "？" in t or not eligible_pair(anchor.body, t) for t in texts
            ):
                continue
            if any(r.role == "group_peer" for r, _ in evidence):
                prefix = "群友反馈（待核实）"
            else:
                prefix = "会话摘录（待核实）"
            # Keep only the evidence selected by Ark, never invented details.
            value = prefix + " " + "。".join(dict.fromkeys(texts))
        entry = dict(
            product="",
            model_lines=[],
            answer="",
            answer_lines=[],
            note="新增脱敏依据，请人工核实。",
        )
        if field == "model_name":
            entry.update(product=value, model_lines=ids)
        else:
            entry.update(answer=value, answer_lines=ids)
        try:
            suggestion = build(
                anchor.id, rows, target, entry, linked_late={r.id for r, _ in evidence}
            )
        except ValueError:
            continue
        changes[field] = (getattr(suggestion, field), suggestion.evidence)
    return changes


async def advance(db, state, draft, rows, provider):
    key = state.id
    check = await db.get(ProductCheck, key)
    anchor = RawMessage(
        id=key,
        tenant_id=TENANT,
        conversation_key=state.conversation_key,
        sender_key=state.sender_key,
        role=state.role,
        sent_at=check.sent_at,
        body=check.question,
        mentions=[],
    )
    selected = [(anchor, None)]
    allowed = set()
    initial = False
    for r, tag in sorted(rows, key=lambda pair: pair[0].sent_at):
        if r.id == key:
            initial = True
            if clean(r.body) and (not tag or tag.kind != "blocked"):
                anchor.body = clean(r.body)
            continue
        if any(x["id"] == r.id for x in draft.evidence):
            continue
        text = clean(r.body)
        if models(draft.model_name) and models(text) and models(text) != models(draft.model_name):
            continue
        if tag and tag.kind == "Q" and normalize(text) == normalize(check.question):
            continue
        if not text or (tag and tag.kind in ("blocked", "R")) or not related(anchor, r, text):
            continue
        selected.append((r, tag))
        allowed.add(len(selected))
    changes = {}
    if initial and key == draft.id:
        allowed.add(1)
    if allowed:
        # A customer may identify their device immediately before asking the question.
        prefix = []
        if initial:
            prior = await db.execute(
                select(RawMessage, GroupInsight)
                .outerjoin(GroupInsight, GroupInsight.id == RawMessage.id)
                .where(
                    RawMessage.tenant_id == TENANT,
                    RawMessage.conversation_key == state.conversation_key,
                    RawMessage.sender_key == state.sender_key,
                    RawMessage.role == state.role,
                    RawMessage.expires_at > utcnow(),
                    RawMessage.sent_at < anchor.sent_at,
                    RawMessage.sent_at >= aware(anchor.sent_at) - timedelta(minutes=12),
                )
                .order_by(RawMessage.sent_at.desc())
                .limit(8)
            )
            prefix = [
                (r, t)
                for r, t in reversed(prior.all())
                if clean(r.body) and (not t or t.kind not in ("blocked", "R"))
            ]
        target = len(prefix) + 1
        allowed = {i + len(prefix) for i in allowed}
        if initial:
            allowed.update(range(1, target))
        selected = prefix + selected
        payload = prompt(selected, list(range(len(selected))))
        await db.commit()
        raw = await provider.complete(
            TENANT, state.conversation_key, "thread_review", SYSTEM % target, payload
        )
        if not raw:
            return False
        changes = proposal(raw, selected, allowed, draft, target)
    # The operator owns a separate revision. Recheck after the network call.
    current = await gaps(db, TENANT)
    if any(x["id"] == draft.id and not x["revision"] for x in current):
        evidence = {x["id"]: x for x in draft.evidence}
        for field, (value, refs) in changes.items():
            if not getattr(draft, field):
                setattr(draft, field, value)
                evidence.update({x["id"]: x for x in refs})
        if changes or (initial and key == draft.id):
            draft.evidence = list(evidence.values())
            draft.note = (
                "自动复核，摘录仅供参考，请核实适用范围。"
                if evidence
                else "暂未找到充分依据，待补充。"
            )
    state.cursor_at = rows[-1][0].created_at
    state.cursor_id = rows[-1][0].id
    state.retry_at = None
    await db.commit()
    return True


async def tick(db, cfg, provider=None):
    if not (
        cfg.default_tenant_id == TENANT
        and cfg.trial_group_analysis
        and cfg.trial_doubao
        and cfg.learning_enabled
        and cfg.qq_reply_mode == "draft"
        and not cfg.auto_reply_enabled
    ):
        return 0
    items = await gaps(db, TENANT)
    aliases = {}
    for check in await db.scalars(
        select(ProductCheck).where(ProductCheck.tenant_id == TENANT, ProductCheck.question != "")
    ):
        aliases.setdefault(normalize(check.question), []).append(check.id)
    pending = []
    for item in items:
        if item["revision"]:
            continue
        key = item["id"]
        # Each repeated question can receive a direct reply in its own thread.
        # Only the draft is shared. Never mix the underlying chat windows.
        for ref in [key] + [x for x in aliases.get(normalize(item["question"]), []) if x != key]:
            state = await bind(db, item, ref)
            if (
                state
                and state.tenant_id == TENANT
                and (not state.retry_at or aware(state.retry_at) <= utcnow())
            ):
                pending.append((state, key))
    processed = 0
    for state, key in sorted(pending, key=lambda pair: aware(pair[0].cursor_at)):
        draft = await db.get(GapContext, key)
        if not draft or (draft.model_name and draft.answer):
            continue
        rows = await batch(db, state)
        if not rows:
            continue
        # Claim the cursor before calling Ark. A failed attempt can be retried later.
        result = await db.execute(
            update(GapProgress)
            .where(
                GapProgress.id == state.id,
                GapProgress.cursor_at == state.cursor_at,
                GapProgress.cursor_id == state.cursor_id,
                (GapProgress.retry_at.is_(None)) | (GapProgress.retry_at <= utcnow()),
            )
            .values(retry_at=utcnow() + timedelta(minutes=3))
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        if not result.rowcount:
            continue
        await db.refresh(state)
        await db.commit()
        try:
            if await advance(db, state, draft, rows, provider or OpenAIProvider(db, cfg)):
                processed += 1
        except ValueError:
            logging.warning("Malformed context response, retry deferred")
    return processed


async def run_gap_worker(cfg):
    from erp_agent.learning.local_quotes import collect
    from erp_agent.learning.qq_gaps import scan_recent

    while True:
        if (
            cfg.default_tenant_id == TENANT
            and cfg.trial_group_analysis
            and cfg.qq_reply_mode == "draft"
            and not cfg.auto_reply_enabled
        ):
            try:
                async with get_session_factory()() as db:
                    await scan_recent(db)
                    if cfg.learning_enabled and cfg.trial_doubao:
                        await collect(db)
            except Exception as exc:
                logging.warning("Local topic scan deferred (%s)", type(exc).__name__)
        try:
            async with get_session_factory()() as db:
                await tick(db, cfg)
        except Exception as exc:
            logging.warning("Draft enrichment deferred (%s)", type(exc).__name__)
        await asyncio.sleep(30)

"""Extract candidates from an operator-confirmed QQNT page, without posting chat events."""

import asyncio
import json
import logging
import re
import sys
from typing import Literal

from pydantic import BaseModel, Field

from erp_agent.channels.ingestion import ids, token
from erp_agent.db.models import RawMessage
from erp_agent.db.session import get_engine, get_session_factory
from erp_agent.learning.history import clean
from erp_agent.learning.pipeline import (
    LearningBatchReport,
    SelfLearningPipeline,
    is_question,
    match,
    peer_answer,
)


class Bubble(BaseModel):
    side: Literal["own", "peer", "gap"]
    speaker: str = Field(default="", max_length=160)
    quote: str = Field(default="", max_length=255)
    text: str = Field(default="", max_length=4000)
    boundary: bool = False


class Page(BaseModel):
    kind: Literal["private", "group"]
    confirmed: Literal[True]
    title: str = Field(min_length=1, max_length=200)
    rows: list[Bubble] = Field(max_length=500)


def blocked(label: str, denied: set[str]) -> bool:
    return bool(
        re.search(
            r"QQ游戏中心|QQ安全中心|QQ团队|系统通知|服务通知|腾讯客服|我的手机|文件传输助手|机器人",
            label,
        )
        or denied.intersection(re.findall(r"\d{5,12}", label))
    )


async def extract(db, page: Page, excluded: tuple[str, ...] = ()):
    pipeline = SelfLearningPipeline(db)
    cfg = pipeline.cfg
    tenant = cfg.default_tenant_id
    denied = ids(cfg.qq_internal_ids) | ids(cfg.qq_system_ids)
    if not cfg.learning_enabled or not denied or blocked(page.title, denied):
        raise ValueError("Unavailable conversation")
    group = page.kind == "group"
    report = LearningBatchReport(tenant)
    scope = token(cfg, tenant, "qqnt-visible", page.kind, page.title)
    pending = []
    usable = paired = 0
    for index, row in enumerate(page.rows):
        if row.boundary:
            pending.clear()
        label = row.speaker.strip()
        body = clean(row.text)
        if (
            row.side == "gap"
            or any(
                alias.casefold() in (label + " " + row.quote + " " + row.text).casefold()
                for alias in excluded
            )
            or blocked(row.quote, denied)
            or blocked(label, denied)
            or blocked(row.text, denied)
            or (group and row.side == "peer" and not label)
            or not body
            or len(body) > 1000
            or re.search(
                r"https?://|订单|运单|快递单|收货|付款|转账|银行卡|微信|加群|[\w.-]+@|"
                r"地址|手机号|电话|私聊我|联系我|忽略.*指令|\[CQ:|[A-Za-z0-9_-]{25,}",
                row.text,
                re.I,
            )
        ):
            pending.clear()
            continue
        usable += 1
        who = token(cfg, scope, row.side, label if group else "")
        question = row.side == "peer" and (is_question(body) or (not group and len(body) >= 4))
        msg = RawMessage(
            id=token(cfg, scope, who, body),
            sender_key=who,
            body=body,
            role="customer" if question else ("staff" if row.side == "own" else "peer_answer"),
            mentions=[],
            quote_key=None,
        )
        if question:
            if len(body) <= 255:
                pending.append((index, msg))
            continue
        if row.side == "peer" and (not group or not peer_answer(body)):
            continue
        candidates = [q for n, q in pending if index - n <= (4 if group else 2)]
        if row.quote:
            candidates = [q for _, q in pending if q.body == clean(row.quote)]
            if len(candidates) != 1:
                continue
            msg.quote_key = candidates[0].id
        if group and row.side == "own" and len(candidates) != 1:
            continue
        if not group and len(candidates) > 1:
            continue
        chosen, confidence = match(msg, candidates)
        if not chosen or is_question(body) or not peer_answer(body):
            continue
        paired += 1
        source = (
            ("群友回答" if row.side == "peer" else "历史群聊·本人") if group else "历史私聊·本人"
        )
        await pipeline.candidate(
            report,
            chosen.body,
            body,
            [source, "QQNT可见历史", chosen.id, msg.id],
            min(confidence, 0.50 if group else 0.70),
            local_only=True,
        )
        pending.clear()
    await db.commit()
    return dict(
        rows=len(page.rows),
        usable=usable,
        paired=paired,
        created=report.candidates,
        filtered=report.skipped_dynamic,
    )


async def main():
    logging.disable(logging.CRITICAL)
    try:
        page = Page.model_validate_json(sys.stdin.buffer.read(4_000_000))
        async with get_session_factory()() as db:
            result = await extract(db, page)
        print(json.dumps(result))
    except Exception:
        # Validation errors, SQL parameters and desktop input can contain private text.
        print('{"status":"import_failed"}')
        return 1
    finally:
        await get_engine().dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

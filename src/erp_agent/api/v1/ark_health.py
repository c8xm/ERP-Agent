"""Aggregate, authenticated, read-only workbench report for the trial account."""

import asyncio
import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.ark_usage import CST, SUCCESS, last_call, retry_at, utc
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import (
    DailyBudget,
    DemandCheck,
    GroupInsight,
    ProductCheck,
    RawMessage,
    ThreadCheck,
    Usage,
)
from erp_agent.db.session import get_db_session, get_session_factory
from erp_agent.learning.group_study import TRUST
from erp_agent.learning.group_triage import TENANT
from erp_agent.llm import OpenAIProvider

router = APIRouter(dependencies=[Depends(require_internal_auth)])


async def monitor_ark(cfg):
    while True:
        try:
            async with get_session_factory()() as db:
                due = retry_at(await last_call(db, TENANT))
                if due and due <= utcnow():
                    await db.commit()
                    await OpenAIProvider(db, cfg).complete(
                        TENANT, "ark-monitor", "health_probe", "", ""
                    )
        except Exception as exc:
            logging.warning("Ark check deferred (%s)", type(exc).__name__)
        await asyncio.sleep(30)


async def backlog(db, now):
    def missing(model):
        return ~exists().where(model.id == RawMessage.id, model.tenant_id == TENANT)

    group = RawMessage.role.in_(list(TRUST))
    condition = (
        missing(DemandCheck)
        | missing(ProductCheck)
        | (group & (missing(GroupInsight) | missing(ThreadCheck)))
    )
    count, expires = (
        await db.execute(
            select(func.count(), func.min(RawMessage.expires_at)).where(
                RawMessage.tenant_id == TENANT,
                RawMessage.expires_at > now,
                RawMessage.created_at <= now - timedelta(seconds=90),
                group | (RawMessage.role == "customer"),
                condition,
            )
        )
    ).one()
    topics = await db.scalar(
        select(func.count())
        .select_from(DemandCheck)
        .where(DemandCheck.tenant_id == TENANT, DemandCheck.title != "", DemandCheck.topic == "")
    )
    return dict(messages=count, topics=topics, expires=utc(expires) if expires else None)


async def report(db, cfg, now):
    today = (now + CST).date()
    start = (now + CST).replace(hour=0, minute=0, second=0, microsecond=0) - CST
    days = {
        str(today - timedelta(days=n)): dict(tokens=0, unpriced=0, cost=0.0, failed=0, held=0, ok=0)
        for n in range(7)
    }
    rows = await db.execute(
        select(Usage.created_at, Usage.status, Usage.tokens, Usage.cost, Usage.model).where(
            Usage.tenant_id == TENANT,
            Usage.created_at >= start - timedelta(days=6),
            Usage.created_at <= now,
        )
    )
    for time, status, tokens, cost, model in rows:
        day = days[str((utc(time) + CST).date())]
        if status in SUCCESS:
            day["ok"] += 1
        elif status != "reserved":
            day["failed"] += 1
        if status == "ok" or cost is not None:
            day["tokens"] += tokens
            if cost is not None:
                day["cost"] += cost
            elif day["unpriced"] >= 0 and model.startswith("doubao-seed-2-2-turbo-"):
                day["unpriced"] += tokens
            else:
                day["unpriced"] = -1
        else:
            day["held"] += tokens
    for day in days.values():
        unpriced = day.pop("unpriced")
        day["low"] = round(day["cost"] + unpriced * 0.15 / 1e6, 6) if unpriced >= 0 else None
        day["high"] = round(day["cost"] + unpriced * 15 / 1e6, 6) if unpriced >= 0 else None
        del day["cost"]
    used = (
        await db.scalar(
            select(DailyBudget.tokens).where(
                DailyBudget.id == f"{TENANT}:{today}", DailyBudget.tenant_id == TENANT
            )
        )
        or 0
    )
    last = await last_call(db, TENANT)
    success = await db.scalar(
        select(func.max(Usage.updated_at)).where(
            Usage.tenant_id == TENANT, Usage.status.in_(SUCCESS)
        )
    )
    return dict(
        status=(last.status if last else "waiting") if cfg.trial_doubao else "disabled",
        retry=retry_at(last),
        success=utc(success) if success else None,
        days=days,
        budget=cfg.llm_daily_token_budget,
        used=used,
        low_budget=used + 128 + cfg.llm_max_output_tokens > cfg.llm_daily_token_budget,
        backlog=await backlog(db, now),
    )


@router.get("/ark-health")
async def health(tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)):
    if tenant != TENANT:
        raise HTTPException(404)
    return await report(db, get_settings(), utcnow())

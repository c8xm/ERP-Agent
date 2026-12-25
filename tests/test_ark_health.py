from datetime import timedelta

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from erp_agent.api.v1.ark_health import health, report
from erp_agent.ark_usage import CST, estimate
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, DemandCheck, RawMessage, ReplyDraft, Usage
from erp_agent.learning.demand import extract
from erp_agent.learning.demand_topics import cluster
from erp_agent.learning.group_study import study
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.product_focus import scan
from erp_agent.learning.thread_worker import review_once
from erp_agent.learning.trial_privacy import ARK_URL
from erp_agent.llm import OpenAIProvider


def config():
    return get_settings().model_copy(
        update=dict(
            trial_doubao=True,
            trial_group_analysis=True,
            llm_session_rpm=10,
            default_tenant_id=TENANT,
            llm_daily_token_budget=500000,
            llm_api_key="dummy",
            llm_provider="doubao",
            llm_base_url=ARK_URL,
            llm_model="doubao-seed-2-2-turbo-test",
            llm_input_per_million=None,
            llm_output_per_million=None,
        )
    )


def success(text):
    return httpx.Response(
        200,
        json={
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 10,
                "total_tokens": 110,
                "prompt_tokens_details": {"cached_tokens": 20},
            },
            "choices": [{"message": {"content": text}}],
        },
    )


async def test_recovery(db_session):
    db = db_session
    cfg = config()
    now = utcnow()
    db.add(
        RawMessage(
            id="first",
            tenant_id=TENANT,
            conversation_key="group",
            sender_key="peer",
            body="如何更新掌机系统 13800138000",
            role="group_peer",
            created_at=now - timedelta(minutes=5),
            sent_at=now - timedelta(minutes=5),
            expires_at=now + timedelta(hours=1),
        )
    )
    await db.commit()
    calls = []

    def respond(req):
        calls.append(req)
        assert b"13800138000" not in req.content
        if len(calls) == 1:
            return httpx.Response(
                403, json={"error": {"code": "AccountOverdueError", "message": "secret"}}
            )
        if len(calls) == 2:
            assert b"Reply OK" in req.content and b"secret" not in req.content
            return success("OK")
        if len(calls) == 4:
            return success('[["Q","未知","系统固件","如何更新掌机系统",0]]')
        if len(calls) > 4:
            return success("[]")
        return success('[[[1],1,"如何更新掌机系统"]]')

    provider = OpenAIProvider(db, cfg, httpx.MockTransport(respond))
    assert await extract(db, cfg, provider) == -1
    assert await extract(db, cfg, provider) == -1
    assert not await provider.complete(TENANT, "monitor", "health_probe", "secret", "secret")
    assert len(calls) == 1
    view = await report(db, cfg, utcnow())
    assert view["status"] == "overdue" and view["used"] == 0 and "secret" not in str(view)
    assert view["backlog"]["messages"] == 1 and view["retry"]
    log = await db.scalar(select(Usage))
    log.updated_at = now - timedelta(minutes=6)
    await db.commit()
    assert await provider.complete(TENANT, "monitor", "health_probe", "secret", "secret") == "OK"
    assert await extract(db, cfg, provider) == 1
    assert await extract(db, cfg, provider) == 0
    assert (await db.get(DemandCheck, "first")).title
    assert not await db.scalar(select(ReplyDraft)) and not await db.scalar(select(Candidate))
    view = await report(db, cfg, utcnow())
    assert view["status"] == "ok" and not view["retry"] and view["used"] == 220
    day = next(iter(view["days"].values()))
    assert day["failed"] == 1 and day["tokens"] == 220 and day["low"] == day["high"] == 0.000786
    assert view["backlog"]["messages"] == 1 and view["backlog"]["topics"] == 1
    assert await study(db, cfg, provider) == 1
    await review_once(db, cfg, provider)
    assert await scan(db, cfg, provider) == 1
    assert await cluster(db, cfg, provider) == 1
    assert (await report(db, cfg, utcnow()))["backlog"] == dict(messages=0, topics=0, expires=None)
    assert not await db.scalar(select(ReplyDraft)) and not await db.scalar(select(Candidate))


@pytest.mark.parametrize(
    "code,label",
    [
        (401, "auth"),
        (403, "forbidden"),
        (429, "limited"),
        (503, "server"),
        (200, "malformed"),
        (0, "network"),
    ],
)
async def test_incident(db_session, code, label):
    def respond(req):
        if not code:
            raise httpx.ReadTimeout("secret")
        return httpx.Response(code, json={})

    cfg = config()
    provider = OpenAIProvider(db_session, cfg, httpx.MockTransport(respond))
    assert not await provider.complete(TENANT, "test", "clarification", "help", "掌机")
    view = await report(db_session, cfg, utcnow())
    assert view["status"] == label and view["retry"]
    assert (view["used"] == 0) == (code in (401, 403, 429))
    assert await db_session.scalar(select(func.count()).select_from(Usage)) == 1


async def test_cst_rollover_and_tenant(db_session):
    cfg = config()
    cfg.llm_daily_token_budget = 0
    now = (utcnow() + CST).replace(hour=0, minute=0, second=5, microsecond=0) - CST
    for tenant, seconds, status in [(TENANT, 6, "ok"), (TENANT, 1, "failed"), ("another", 2, "ok")]:
        dt = now - timedelta(seconds=seconds)
        db_session.add(
            Usage(
                tenant_id=tenant,
                created_at=dt,
                updated_at=dt,
                model=cfg.llm_model,
                status=status,
                client_key="key",
                purpose="test",
                tokens=100,
            )
        )
    await db_session.commit()
    view = await report(db_session, cfg, now)
    today, yesterday = list(view["days"].values())[:2]
    assert today["tokens"] == 0 and today["held"] == 100 and view["low_budget"]
    assert yesterday["tokens"] == 100 and yesterday["high"] == 0.0015
    with pytest.raises(HTTPException):
        await health("another", db_session)
    cfg.llm_input_per_million = 1
    cfg.llm_output_per_million = 2
    assert estimate(cfg, dict(prompt_tokens=100, completion_tokens=50)) == 0.0002

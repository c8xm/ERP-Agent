"""OpenAI-compatible chat with durable per-attempt reservations and no prompt logging."""

import asyncio
import json
import time
from datetime import timedelta
from typing import Protocol

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.ark_usage import error_kind, estimate, last_call, retry_at
from erp_agent.channels.ingestion import token
from erp_agent.core.config import Settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import DailyBudget, Usage
from erp_agent.learning.pii_redactor import redact_pii


def safe_prompt(state: dict) -> str:
    facts = [redact_pii(h["content"]).redacted_text[:900] for h in state.get("static_hits", [])[:2]]
    return json.dumps(
        {"question": redact_pii(state["user_text"]).redacted_text[:600], "knowledge": facts},
        ensure_ascii=False,
    )


class LLMProvider(Protocol):
    async def complete(
        self, tenant: str, client: str, purpose: str, system: str, prompt: str
    ) -> str | None: ...


class OpenAIProvider:
    def __init__(
        self, db: AsyncSession, cfg: Settings, transport: httpx.AsyncBaseTransport | None = None
    ):
        self.bind = db.bind
        self.cfg = cfg
        self.transport = transport

    async def reserve(
        self, tenant: str, client: str, purpose: str, amount: int
    ) -> tuple[str, str] | None:
        now = utcnow()
        day = f"{tenant}:{(now + timedelta(hours=8)).date()}"
        key = token(self.cfg, tenant, client)
        async with AsyncSession(self.bind, expire_on_commit=False) as db:
            ins = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
            await db.execute(
                ins(DailyBudget)
                .values(id=day, tenant_id=tenant, tokens=0)
                .on_conflict_do_nothing(index_elements=["id"])
            )
            reserved = await db.scalar(
                update(DailyBudget)
                .where(
                    DailyBudget.id == day,
                    DailyBudget.tokens + amount <= self.cfg.llm_daily_token_budget,
                )
                .values(tokens=DailyBudget.tokens + amount)
                .returning(DailyBudget.id)
            )
            if not reserved:
                return None
            if self.cfg.trial_doubao:
                resume = retry_at(await last_call(db, tenant))
                if resume and (
                    now < resume
                    or await db.scalar(
                        select(Usage.id)
                        .where(
                            Usage.tenant_id == tenant,
                            Usage.status == "reserved",
                            Usage.created_at
                            >= now - timedelta(seconds=self.cfg.llm_timeout_seconds + 5),
                        )
                        .limit(1)
                    )
                ):
                    return None
                if purpose == "health_probe" and not resume:
                    return None
            count = await db.scalar(
                select(func.count())
                .select_from(Usage)
                .where(Usage.client_key == key, Usage.created_at >= now - timedelta(minutes=1))
            )
            if (count or 0) >= self.cfg.llm_session_rpm:
                return None
            log = Usage(
                tenant_id=tenant,
                client_key=key,
                model=self.cfg.llm_model,
                purpose=purpose,
                tokens=amount,
                status="reserved",
            )
            db.add(log)
            await db.commit()
            return day, log.id

    async def complete(
        self, tenant: str, client: str, purpose: str, system: str, prompt: str
    ) -> str | None:
        c = self.cfg
        if not c.llm_api_key or c.llm_provider not in {"deepseek", "doubao"}:
            return None
        if c.trial_doubao:
            from erp_agent.learning.trial_privacy import ARK_URL, outbound

            if (
                tenant != "nap-trial"
                or c.llm_provider != "doubao"
                or c.llm_base_url.rstrip("/") != ARK_URL
            ):
                return None
            if purpose == "health_probe":
                system, clean = "Reply OK", "OK"
            else:
                clean = outbound(purpose, prompt)
            if not clean:
                return None
        else:
            clean = redact_pii(prompt).redacted_text
        payload = {
            "model": c.llm_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": clean}],
            "temperature": c.llm_temperature,
            "max_tokens": min(8, c.llm_max_output_tokens)
            if purpose in {"health_probe", "faq_pick", "case_review"}
            else c.llm_max_output_tokens,
        }
        if c.llm_provider == "deepseek" or (
            c.llm_provider == "doubao" and c.llm_model.startswith("doubao-seed-2-2-turbo-")
        ):
            payload["thinking"] = {"type": "disabled"}
        hold = len((system + clean).encode()) + 128 + payload["max_tokens"]
        async with httpx.AsyncClient(
            timeout=c.llm_timeout_seconds, transport=self.transport
        ) as http:
            for attempt in range(c.llm_max_retries + 1):
                ticket = await self.reserve(tenant, client, purpose, hold)
                if not ticket:
                    return None
                start = time.monotonic()
                result = cost = None
                retry = False
                actual = hold
                status = "malformed"
                try:
                    async with asyncio.timeout(c.llm_timeout_seconds):
                        resp = await http.post(
                            c.llm_base_url.rstrip("/") + "/chat/completions",
                            headers={"Authorization": "Bearer " + c.llm_api_key},
                            json=payload,
                        )
                    resp.raise_for_status()
                    data = resp.json()
                    usage = data.get("usage") or {}
                    total = usage.get("total_tokens")
                    measured = type(total) is int and total > 0
                    if measured:
                        actual = total
                        cost = estimate(c, usage)
                    content = data["choices"][0]["message"]["content"]
                    if isinstance(content, str):
                        result = redact_pii(content).redacted_text.strip()
                    if result:
                        status = "ok" if measured else "unmetered"
                except httpx.HTTPStatusError as exc:
                    status = error_kind(exc.response)
                    if c.trial_doubao and exc.response.status_code in (400, 401, 403, 404, 429):
                        actual = 0
                    retry = exc.response.status_code == 429 or exc.response.status_code >= 500
                except (httpx.TransportError, TimeoutError):
                    status = "network"
                    retry = True
                except (KeyError, ValueError, TypeError, IndexError, AttributeError):
                    pass
                async with AsyncSession(self.bind) as db:
                    await db.execute(
                        update(DailyBudget)
                        .where(DailyBudget.id == ticket[0])
                        .values(tokens=DailyBudget.tokens - hold + actual)
                    )
                    await db.execute(
                        update(Usage)
                        .where(Usage.id == ticket[1])
                        .values(
                            tokens=actual,
                            cost=cost,
                            status=status if c.trial_doubao else ("ok" if result else "failed"),
                            duration_ms=int(1000 * (time.monotonic() - start)),
                        )
                    )
                    await db.commit()
                if c.trial_doubao or not retry or attempt == c.llm_max_retries:
                    return result
                await asyncio.sleep(0.25 * 2**attempt)
        return None

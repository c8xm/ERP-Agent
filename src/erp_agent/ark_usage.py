"""Trial Ark call accounting. Store only fixed status labels, never response bodies."""

from datetime import UTC, timedelta

from sqlalchemy import select

from erp_agent.db.models import Usage

CST = timedelta(hours=8)
SUCCESS = {"ok", "unmetered"}
DELAY = {
    "overdue": 300,
    "auth": 300,
    "forbidden": 300,
    "invalid": 300,
    "limited": 60,
    "server": 60,
    "network": 60,
    "malformed": 60,
    "failed": 60,
}


def utc(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def error_kind(resp):
    code = resp.status_code
    try:
        reason = resp.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        reason = None
    if reason == "AccountOverdueError":
        return "overdue"
    if code >= 500:
        return "server"
    return {401: "auth", 403: "forbidden", 429: "limited"}.get(code, "invalid")


def estimate(cfg, usage):
    inp, out = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if not all(type(n) is int and n >= 0 for n in (inp, out)):
        return None
    a, b = cfg.llm_input_per_million, cfg.llm_output_per_million
    if a is not None and b is not None:
        return (inp * a + out * b) / 1e6
    if (
        a is None
        and b is None
        and cfg.trial_doubao
        and cfg.llm_model.startswith("doubao-seed-2-2-turbo-")
    ):
        # Ark standard online text inference, CNY per million tokens.
        details = usage.get("prompt_tokens_details")
        cached = details.get("cached_tokens", 0) if isinstance(details, dict) else 0
        if type(cached) is not int or not 0 <= cached <= inp:
            cached = 0
        return ((inp - cached) * 3 + cached * 0.15 + out * 15) / 1e6
    return None


async def last_call(db, tenant):
    return await db.scalar(
        select(Usage)
        .where(Usage.tenant_id == tenant, Usage.status != "reserved")
        .order_by(Usage.updated_at.desc())
        .limit(1)
    )


def retry_at(last):
    if last and last.status in DELAY:
        return utc(last.updated_at) + timedelta(seconds=DELAY[last.status])
    return None

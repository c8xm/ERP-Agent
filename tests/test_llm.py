import httpx
from sqlalchemy import select

from erp_agent.core.config import Settings
from erp_agent.db.models import Usage
from erp_agent.llm import OpenAIProvider, safe_prompt


async def test_minimal_prompt_and_budget(db_session):
    state = dict(
        user_text="固件 13800000000",
        customer_profile={"name": "secret"},
        orders=[{"address": "secret"}],
        static_hits=[{"content": "教程"}],
    )
    calls = []

    def respond(req):
        calls.append(req)
        assert b"secret" not in req.content and b"13800000000" not in req.content
        if len(calls) == 1:
            return httpx.Response(429)
        return httpx.Response(
            200, json={"usage": {"total_tokens": 10}, "choices": [{"message": {"content": "教程"}}]}
        )

    cfg = Settings(llm_api_key="mock", llm_session_rpm=2)
    model = OpenAIProvider(db_session, cfg, httpx.MockTransport(respond))
    args = ("t", "c", "chat", "help", safe_prompt(state))
    assert await model.complete(*args) == "教程"
    assert await model.complete(*args) is None
    cfg.llm_daily_token_budget = 0
    assert await model.complete("t", "other", "chat", "help", "test") is None
    assert len(calls) == 2
    assert (await db_session.scalar(select(Usage).where(Usage.status == "ok"))).tokens == 10

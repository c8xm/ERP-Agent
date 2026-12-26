import json
import time
from dataclasses import replace

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from erp_agent.adapters.channels.onebot_v11 import OneBotV11Adapter
from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.api.v1.reply_preview import Scenario, preview, summary
from erp_agent.api.v1.reviews import Decision, decide
from erp_agent.channels.approved_reply import allowed, plan
from erp_agent.channels.delivery_policy import persist_silence
from erp_agent.channels.guards import HumanTakeoverGuard, MessageDebouncer
from erp_agent.channels.orchestrator import ChannelOrchestrator
from erp_agent.core.config import get_settings
from erp_agent.db.models import Candidate, ConversationTurn, ReplyDraft

Q = "测试掌机外壳是什么材质？"
A = "测试掌机的外壳为铝合金材质。"


async def approve(db, tenant):
    row = Candidate(
        id="source", tenant_id=tenant, question=Q, answer=A, confidence=1, sources=["local"]
    )
    db.add(row)
    await db.commit()
    assert (await plan(db, tenant, Q)).decision == "draft"
    await decide(db, tenant, "source", Decision(action="approve"))
    await db.commit()


async def test_no_side_effect_preview(db_session):
    tenant = "nap-trial"
    db = db_session
    await approve(db, tenant)
    assert (await summary(tenant, db))["approved"] == 1
    assert (await preview(Scenario(question=Q[:-1]), tenant, db))["answer"] == A
    for text, kind in [
        ("退 款", "human"),
        ("快递进度", "human"),
        ("发票 13800138000", "human"),
        ("刷机前怎么检查系统", "draft"),
        ("另一款掌机外壳是什么材质", "draft"),
    ]:
        assert (await plan(db, tenant, text)).decision == kind
    assert (await plan(db, tenant, Q, group=True)).decision == "ignore"
    assert (await plan(db, tenant, Q, group=True, mentioned=True)).decision == "match"
    assert (await plan(db, tenant, Q, plain=False)).decision == "human"
    assert (await plan(db, "other", Q)).decision == "draft"
    with pytest.raises(HTTPException):
        await preview(Scenario(question=Q), "other", db)
    assert not await db.scalar(select(ReplyDraft)) and not await db.scalar(select(ConversationTurn))


@pytest.mark.parametrize("case", ["private", "group", "wrong", "timeout", "muted", "trial"])
async def test_route(db_session, session_factory, monkeypatch, case):
    cfg = get_settings()
    tenant = "nap-trial" if case == "trial" else "sim"
    for k, v in dict(
        default_tenant_id=tenant,
        qq_auto_account="100001",
        qq_auto_peers="200002",
        qq_auto_groups="300003",
        qq_allowed_group_ids="300003",
        qq_internal_ids="400004",
        qq_system_ids="500005",
        qq_auto_adapter="onebot_v11",
        qq_reply_mode="auto",
        auto_reply_enabled=True,
        onebot_api_url="http://example.test",
        onebot_access_token="fake",
        onebot_webhook_secret="fake",
    ).items():
        monkeypatch.setattr(cfg, k, v)
    await approve(db_session, tenant)
    sends = []

    def respond(req):
        if req.url.path == "/get_login_info":
            return httpx.Response(
                200, json={"retcode": 0, "data": {"user_id": 999999 if case == "wrong" else 100001}}
            )
        sends.append((req.url.path, json.loads(req.content)))
        if case == "timeout":
            raise httpx.ReadTimeout("uncertain")
        return httpx.Response(200, json={"retcode": 0, "data": {"message_id": 123}})

    adapter = OneBotV11Adapter(
        expected_account="100001",
        api_url=cfg.onebot_api_url,
        http_transport=httpx.MockTransport(respond),
    )
    flow = ChannelOrchestrator(
        silence_guard=HumanTakeoverGuard(),
        session_factory=session_factory,
        erp_factory=BuiltInERPConnector,
        adapter_resolver=lambda _: adapter,
        faq_policy=plan,
        allow_faq_delivery=True,
    )
    group = case == "group"
    segments = [{"type": "text", "data": {"text": Q}}]
    if group:
        segments.insert(0, {"type": "at", "data": {"qq": "100001"}})
    msg = await adapter.parse_inbound(
        dict(
            self_id=100001,
            user_id=200002,
            message_id=1,
            post_type="message",
            message_type="group" if group else "private",
            sub_type="friend",
            group_id=300003,
            time=int(time.time()),
            message=segments,
        ),
        default_tenant_id=tenant,
    )
    agg = MessageDebouncer._merge([msg])
    assert not allowed(replace(agg, account="666666"), cfg)
    assert not allowed(replace(agg, event_time=1), cfg)
    assert not allowed(replace(agg, external_user_id="400004"), cfg)
    assert not allowed(replace(agg, plain=False), cfg)
    if case == "muted":
        await persist_silence(db_session, tenant, "qq", agg.conversation_id, 1800)
    result = await flow._process_aggregated(agg)
    assert result.status == dict(
        wrong="failed", muted="silenced", timeout="unknown", trial="draft"
    ).get(case, "replied")
    if case in ("private", "group", "timeout"):
        assert (await flow._process_aggregated(agg)).status == "draft"
        assert len(sends) == 1 and sends[0][1]["message"] == A
        assert sends[0][0] == ("/send_group_msg" if group else "/send_private_msg")
        assert sends[0][1]["group_id" if group else "user_id"] == (300003 if group else 200002)
    else:
        assert not sends

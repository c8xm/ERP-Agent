import json
import os

import httpx
from sqlalchemy import select

from erp_agent.channels.nap_lab import Scope, Trial
from erp_agent.core.config import Settings, get_settings
from erp_agent.db.models import Candidate, ConversationTurn, KnowledgeDocument, ReplyDraft, Usage
from erp_agent.learning.pipeline import SelfLearningPipeline
from erp_agent.learning.trial_privacy import ARK_URL, outbound
from erp_agent.llm import OpenAIProvider


def test_untrusted_prompt():
    assert outbound("learning", '{"q":"abc","a":"abcd","sender":"123"}') is None
    assert outbound("chat", '{"question":"abc","knowledge":[{}]}') is None
    assert outbound("other", "raw") is None
    assert outbound("learning", '{"q":"成都市测试路","a":"x"}') is None


async def test_payload(db_session):
    cfg = get_settings().model_copy(
        update=dict(
            trial_doubao=True, llm_api_key="fake", llm_provider="doubao", llm_base_url=ARK_URL
        )
    )
    seen = []

    def check(req):
        seen.append(req.content.decode())
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = OpenAIProvider(db_session, cfg, httpx.MockTransport(check))
    q = (
        "我叫王小明，电话１３８ ００１３ ８０００，QQ:12345，"
        "alice@example.org，@李四 固件怎么更新？"
    )
    data = json.dumps(
        {
            "q": q,
            "a": "核对固件，收货地址：幸福街12号，微信abc999，https://site.demo/p，SN-ABCD1234",
        }
    )
    assert await provider.complete("nap-trial", "customer", "learning", "extract", data) == "ok"
    assert len(seen) == 1
    content = json.loads(seen[0])["messages"][1]["content"]
    assert "固件" in content
    for value in (
        "王小明",
        "李四",
        "138",
        "１３８",
        "12345",
        "alice",
        "幸福街",
        "abc999",
        "site.demo",
        "ABCD",
        "customer",
    ):
        assert value not in content
    cfg.llm_base_url = "https://invalid.example"
    assert await provider.complete("nap-trial", "customer", "learning", "extract", data) is None
    assert len(seen) == 1


async def test_ark_flow(session_factory, db_session, monkeypatch):
    cfg = get_settings()
    live = os.getenv("ERP_TEST_ARK_SYNTHETIC") == "1"
    monkeypatch.setattr(cfg, "trial_doubao", True)
    monkeypatch.setattr(cfg, "default_tenant_id", "nap-trial")
    if live:
        local = Settings()
        assert local.llm_provider == "doubao" and local.llm_base_url.rstrip("/") == ARK_URL
        for key in ("llm_api_key", "llm_provider", "llm_model", "llm_base_url"):
            monkeypatch.setattr(cfg, key, getattr(local, key))
    else:
        monkeypatch.setattr(cfg, "llm_api_key", "fake")

        async def complete(self, tenant, client, purpose, system, prompt):
            if purpose == "learning":
                return prompt
            assert purpose == "clarification" and prompt == "设备型号"
            return "请问您的设备型号是什么？"

        monkeypatch.setattr(OpenAIProvider, "complete", complete)
    lab = Trial(Scope("100001", "all"), session_factory)
    for i, body in enumerate(
        [
            "掌机固件更新前怎么确认版本？",
            "更新固件前，请在系统设置中核对设备型号和版本。",
            "掌机黑屏怎么办？",
            "申请退款",
        ],
        1,
    ):
        e = dict(
            post_type="message",
            self_id=100001,
            message_id=i,
            user_id=300000 + i,
            group_id=600006,
            message_type="private" if i >= 3 else "group",
            message=[dict(type="text", data=dict(text=body))],
        )
        if i == 2:
            e["message"].insert(0, dict(type="reply", data=dict(id=1)))
        await lab.accept(e)
    await lab.flow.flush_pending()
    await SelfLearningPipeline(db_session).run_batch("nap-trial")
    candidate = (await db_session.scalars(select(Candidate))).one()
    assert (
        candidate.status == "pending"
        and "群友回答" in candidate.sources
        and "豆包整理" in candidate.sources
    )
    assert not await db_session.scalar(select(KnowledgeDocument))
    turns = (await db_session.scalars(select(ConversationTurn))).all()
    assert len(turns) == 2 and all(t.metadata_json["needs_human"] for t in turns)
    assert any(
        t.metadata_json.get("draft_source") == "豆包追问"
        and t.ai_draft == "了解了，请问是哪款掌机？"
        and t.metadata_json["case_summary"] == "黑屏"
        for t in turns
    )
    assert not await db_session.scalar(select(ReplyDraft).where(ReplyDraft.receipt.is_not(None)))
    if live:
        used = (await db_session.scalars(select(Usage))).all()
        assert {u.purpose for u in used if u.status == "ok"} == {"learning", "clarification"}

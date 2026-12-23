"""Cross-module acceptance with synthetic contacts and a fake transport."""

from io import BytesIO

from openpyxl import load_workbook
from sqlalchemy import select

from erp_agent.adapters.channels.onebot_v11 import OneBotV11Adapter
from erp_agent.channels.guards import HumanTakeoverGuard
from erp_agent.channels.orchestrator import ChannelOrchestrator
from erp_agent.core.config import get_settings
from erp_agent.db.models import Candidate, RawMessage
from erp_agent.learning.embeddings import Encoder
from erp_agent.learning.pii_redactor import redact_pii
from erp_agent.learning.rag_store import KnowledgeRAGStore
from erp_agent.ports.channel import ChannelDeliveryReceipt, ChannelMessage


async def test_group_to_excel_to_rag(api_client, internal_headers, db_session, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_allowed_group_ids", "517")
    monkeypatch.setattr(cfg, "qq_staff_ids", "113")
    monkeypatch.setattr(cfg, "default_tenant_id", "tenant_alpha")
    url = "/api/v1/channels/onebot/events?immediate=true"
    payload = dict(
        post_type="message",
        message_type="group",
        self_id=11,
        group_id=517,
        user_id=112,
        message_id=8,
        raw_message="掌机外壳是什么材质？",
    )
    assert (await api_client.post(url, json=payload)).json()["status"] == "collected"
    payload.update(
        user_id=113, message_id=9, raw_message="[CQ:reply,id=8]请按照该型号官方说明核对外壳材质。"
    )
    assert (await api_client.post(url, json=payload)).json()["status"] == "human_takeover_activated"
    run = await api_client.post("/api/v1/learning/run", headers=internal_headers)
    assert run.json()["candidates"] == 1
    store = KnowledgeRAGStore(db_session)
    assert not await store.search("tenant_alpha", "外壳材质")
    url = "/api/v1/reviews/excel"
    book = load_workbook(BytesIO((await api_client.get(url, headers=internal_headers)).content))
    book.active["D2"] = "approve"
    buf = BytesIO()
    book.save(buf)
    response = await api_client.post(
        url, files={"file": ("edited.xlsx", buf.getvalue())}, headers=internal_headers
    )
    assert response.json() == {"reviewed": 1}
    assert (await store.search("tenant_alpha", "外壳材质"))[0].source_type == "approved"
    assert not await store.search("other", "外壳材质")
    assert (await db_session.scalars(select(Candidate))).one().confidence == 1
    assert len((await db_session.scalars(select(RawMessage))).all()) == 2


async def test_auto_requires_evidence_and_respects_cooldown(
    db_session, session_factory, monkeypatch, erp
):
    cfg = get_settings()
    for k, v in dict(
        qq_reply_mode="auto",
        auto_reply_enabled=True,
        qq_auto_adapter="onebot_v11",
        qq_internal_ids="111",
        qq_system_ids="333",
        onebot_webhook_secret="test",
        onebot_api_url="http://example.test",
        embedding_provider="local_bge",
    ).items():
        monkeypatch.setattr(cfg, k, v)

    async def fake_embed(self, text):
        return [0.5, 0.5]

    monkeypatch.setattr(Encoder, "embed", fake_embed)
    question = "掌机外壳是什么材质"
    answer = "请核对本型号的官方材质参数。"
    await KnowledgeRAGStore(db_session).upsert_document(
        "accept", title=question, content=answer, source_type="approved"
    )
    sent = []

    async def fake_send(self, reply):
        sent.append(reply.text)
        return ChannelDeliveryReceipt(
            adapter_name="onebot_v11", accepted=True, external_message_id="receipt"
        )

    monkeypatch.setattr(OneBotV11Adapter, "send_reply", fake_send)
    handler = ChannelOrchestrator(
        silence_guard=HumanTakeoverGuard(),
        erp_factory=lambda _: erp,
        session_factory=session_factory,
        adapter_resolver=lambda _: OneBotV11Adapter(),
    )
    for i, (text, status) in enumerate(
        [(question, "replied"), (question, "draft"), ("退款", "handoff")]
    ):
        msg = ChannelMessage(
            tenant_id="accept",
            platform="qq",
            adapter_name="onebot_v11",
            external_message_id=str(i),
            conversation_id="private:999",
            external_user_id="999",
            text=text,
        )
        assert (await handler.handle_inbound(msg, immediate=True)).status == status
    assert sent == [answer]


def test_redaction_chinese_boundaries():
    result = redact_pii(
        "手机138 0000 1111，快递SF100020003000到了，邮箱test@example.com收到，"
        "机身SN-X99已贴，订单ORD-BBBB，<@abc123>"
    ).redacted_text
    for value in ("138", "SF100", "test@", "SN-X", "ORD-B", "abc123"):
        assert value not in result

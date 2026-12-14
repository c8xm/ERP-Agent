"""Tests for PII redaction, static vs dynamic separation, and offline self-learning RAG."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.db.models import ConversationTurn
from erp_agent.learning.pii_redactor import is_static_knowledge_candidate, redact_pii


def test_pii_redactor_masks_sensitive_entities() -> None:
    raw = (
        "客户电话 13812345678，邮箱 buyer@example.com，QQ: 299887766，"
        "订单 ORD-ABCD1234，运单 SF100020003000，机器码 SN-R2-9988，"
        "收货地址 广东省深圳市南山区科技园路88号。"
    )
    res = redact_pii(raw)
    assert res.redaction_count >= 7
    assert "13812345678" not in res.redacted_text
    assert "buyer@example.com" not in res.redacted_text
    assert "299887766" not in res.redacted_text
    assert "ORD-ABCD1234" not in res.redacted_text
    assert "SF100020003000" not in res.redacted_text
    assert "SN-R2-9988" not in res.redacted_text
    assert "科技园路" not in res.redacted_text
    assert "[PHONE]" in res.redacted_text
    assert "[EMAIL]" in res.redacted_text
    assert "[ORDER_NO]" in res.redacted_text
    assert "[TRACKING_NO]" in res.redacted_text
    assert "[SN]" in res.redacted_text
    assert "[ADDRESS]" in res.redacted_text


def test_static_vs_dynamic_knowledge_separation() -> None:
    is_static_dyn, reason_dyn = is_static_knowledge_candidate(
        "KTP-R2 现货还有多少台？",
        "深圳仓目前可用库存 18 台，报价 1399 元。",
    )
    assert is_static_dyn is False
    assert reason_dyn == "dynamic_erp_data_excluded"

    is_static_faq, reason_faq = is_static_knowledge_candidate(
        "镁合金外壳和塑料壳有什么区别，保修多久？",
        "镁合金版本散热更好、手感更扎实，主机同样享受 1 年官方质保。",
    )
    assert is_static_faq is True
    assert reason_faq == "static_knowledge"


@pytest.mark.asyncio
async def test_offline_self_learning_pipeline_redacts_pii_and_excludes_dynamic_turns(
    api_client: AsyncClient,
    db_session: AsyncSession,
    internal_headers: dict[str, str],
) -> None:
    # Insert 2 unlearned conversation turns:
    # Turn A: Dynamic live stock query -> MUST be skipped from static RAG
    # Turn B: Static FAQ with human-edited reply containing PII -> MUST be redacted & learned
    db_session.add_all(
        [
            ConversationTurn(
                tenant_id="tenant_alpha",
                platform="qq",
                conversation_id="c-1",
                external_user_id="u-1",
                user_message="KTP-R2 现在库存还剩几台？",
                final_reply="目前还剩 12 台现货。",
            ),
            ConversationTurn(
                tenant_id="tenant_alpha",
                platform="qq",
                conversation_id="c-2",
                external_user_id="u-2",
                user_message="KTP-R2 固件怎么刷机升级？我的手机号是 13900001111",
                ai_draft="请联系客服获取教程。",
                human_edited_reply=(
                    "刷机教程：下载官方固件包解压到 TF 卡根目录，长按音量+与电源键即可升级；"
                    "售后邮箱 support@ktpocket.example.com，单号 ORD-TEST9988 已备注。"
                ),
                final_reply="刷机教程：下载官方固件包解压到 TF 卡根目录。",
                is_human_takeover=True,
            ),
        ]
    )
    await db_session.commit()

    run_resp = await api_client.post("/api/v1/learning/run", headers=internal_headers)
    assert run_resp.status_code == 200
    report = run_resp.json()
    assert report["scanned_turns"] == 2
    assert report["learned_docs"] == 1
    assert report["skipped_dynamic"] == 1
    assert report["redactions_applied"] >= 3

    # Search RAG: static firmware FAQ is indexed cleanly with ZERO leaked PII
    search_resp = await api_client.get(
        "/api/v1/knowledge/search",
        headers={"X-Tenant-ID": "tenant_alpha"},
        params={"query": "固件刷机升级"},
    )
    assert search_resp.status_code == 200
    hits = search_resp.json()
    assert len(hits) == 1
    assert hits[0]["source_type"] == "human_edit"
    assert "TF 卡根目录" in hits[0]["content"]
    assert "13900001111" not in hits[0]["content"]
    assert "support@ktpocket.example.com" not in hits[0]["content"]
    assert "ORD-TEST9988" not in hits[0]["content"]
    assert "[PHONE]" in hits[0]["content"]

    # Re-running batch is idempotent (all turns already marked learned_at)
    rerun = (await api_client.post("/api/v1/learning/run", headers=internal_headers)).json()
    assert rerun["scanned_turns"] == 0

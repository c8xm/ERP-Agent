import json

from sqlalchemy import func, select

from erp_agent.core.config import get_settings
from erp_agent.db.models import Candidate, ConversationTurn, KnowledgeDocument, RawMessage
from erp_agent.learning import history
from erp_agent.learning.pipeline import SelfLearningPipeline
from erp_agent.llm import OpenAIProvider


async def test_private_and_group_exports(
    tmp_path, api_client, internal_headers, db_session, monkeypatch
):
    cfg = get_settings()
    monkeypatch.setattr(history, "ROOT", tmp_path)
    monkeypatch.setattr(cfg, "qq_internal_ids", "300003")
    monkeypatch.setattr(cfg, "qq_system_ids", "400004")
    monkeypatch.setattr(cfg, "llm_api_key", "never")

    async def forbidden(*args):
        raise AssertionError("No provider calls")

    monkeypatch.setattr(OpenAIProvider, "complete", forbidden)
    body = (
        "2024-05-12 10:30:01 Customer(200002)\n固件怎么更新？电话 13800000000\n"
        "2024-05-12 10:30:20 Owner(100001)\n请在系统设置中核对固件版本和机器型号。\n"
    )
    (tmp_path / "私聊_200002.txt").write_text(body, encoding="utf-8")
    (tmp_path / "private_300003.txt").write_text(
        body.replace("200002", "300003").replace("版本", "隐藏"), encoding="gb18030"
    )
    (tmp_path / "group_222222.csv").write_text(
        "time,sender,text\n1700000000,200002,屏幕保修多久？\n1700000020,222223,屏幕保修期限以官方保修条款为准。\n",
        encoding="utf-8-sig",
    )
    (tmp_path / "bad.json").write_text("broken")
    (tmp_path / "more.jsonl").write_text(
        json.dumps(
            dict(time=1700000000, sender=500005, peer=500005, kind="private", text="固件怎么更新？")
        ),
        encoding="utf-8",
    )
    h = {**internal_headers, "X-Tenant-ID": cfg.default_tenant_id}
    url = "/api/v1/learning/history"
    assert (await api_client.post(url, json={"self_id": "100001"})).status_code == 401
    assert (await api_client.post(url, json={"self_id": "300003"}, headers=h)).status_code == 403
    r = await api_client.post(url, json={"self_id": "100001"}, headers=h)
    assert r.json() == dict(files=4, invalid=1, rows=7, eligible=5, candidates=2)
    assert (await api_client.post(url, json={"self_id": "100001"}, headers=h)).json()[
        "candidates"
    ] == 0
    items = (await db_session.scalars(select(Candidate))).all()
    assert {c.sources[0] for c in items} == {"历史私聊·本人", "群友回答"}
    assert all(
        c.status == "pending" and "13800000000" not in c.question and "隐藏" not in c.answer
        for c in items
    )
    for model in (ConversationTurn, RawMessage, KnowledgeDocument):
        assert not await db_session.scalar(select(func.count()).select_from(model))


async def test_community_only_generates_pending_candidates(api_client, db_session, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_allowed_group_ids", "88888")
    msg = dict(post_type="message", message_type="group", group_id=88888, self_id=100001)
    for i, (sender, body) in enumerate(
        [
            (200002, "摇杆怎么校准？"),
            (300003, "摇杆校准入口在手柄的系统设置里面。"),
            (200002, "屏幕怎么调亮？"),
            (200002, "屏幕设置在掌机的系统设置里面。"),
        ]
    ):
        r = await api_client.post(
            "/api/v1/channels/onebot/events?immediate=true",
            json={**msg, "user_id": sender, "raw_message": body, "message_id": i + 10},
        )
        assert r.json()["status"] == "collected"
    report = await SelfLearningPipeline(db_session).run_batch(cfg.default_tenant_id)
    assert report.candidates == 1
    row = (await db_session.scalars(select(Candidate))).one()
    assert "群友回答" in row.sources and row.confidence <= 0.55 and row.status == "pending"
    assert not await db_session.scalar(select(ConversationTurn))

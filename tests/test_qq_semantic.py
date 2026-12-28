from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from erp_agent.api.v1.reviews import Decision, decide
from erp_agent.channels.approved_reply import plan
from erp_agent.channels.nap_lab import Scope, Trial
from erp_agent.core.config import get_settings
from erp_agent.db.models import Candidate, ConversationTurn, ReplyDraft
from erp_agent.learning import qq_semantic as sem
from erp_agent.learning.faq import ENTRIES
from erp_agent.learning.qq_gaps import TENANT, stage


def test_bluetooth_and_lifespan():
    assert sem.spec_target("KT-R1 的蓝牙版本是多少？") == "KTR1 支持哪个蓝牙版本？"
    assert sem.spec_target("KTR1蓝牙版本是多少，耳机怎么配对") is None
    assert sem.spec_target("KTR3蓝牙版本是几") is None
    assert sem.spec_target("KTR1电池寿命多长") is None
    ask = sem.clarify("KTR1电池寿命多长")
    assert "老化" in ask and "充满一次" in ask and "型号" not in ask


def test_guards():
    t = "KTR1 的电池容量是多少？"
    assert sem.draft_choice("KTR1电池多少毫安", [(0.92, t)], 0.85)
    for question in [
        "KTR2电池多少毫安",
        "KTR1 Pro电池多少毫安",
        "电池多少毫安",
        "KTR1电池坏了",
        "KTR1电池怎么换还有别的问题",
    ]:
        assert not sem.draft_choice(question, [(0.99, t)], 0.85)
    assert not sem.draft_choice("KTR1电池多少毫安", [(0.84, t)], 0.85)
    assert not sem.draft_choice("KTR1电池多少毫安", [(0.92, t), (0.89, t + "2")], 0.85)
    assert not sem.compatible_topic("掌机能不能换主板", "KTR2 上摇杆布局")
    assert not sem.compatible_topic("游戏要如何导入", "游戏存档怎么转移")
    assert not sem.contact_request("怎么联系人工客服退款")


async def test_staging_no_chat_or_overwrite(db_session):
    questions = ["KOS自动存档能关闭吗", "能否关闭KOS自动存档？", "KOS怎么关闭自动存档？"]
    assert await stage(db_session, questions) == 1
    row = await db_session.scalar(select(Candidate))
    assert row.status == "pending" and not row.answer
    row.answer = "保留编辑内容"
    row.question = "人工修改的标题"
    await db_session.commit()
    assert await stage(db_session, questions) == 0
    assert row.answer == "保留编辑内容"


async def test_trial_guarded_semantics(db_session, session_factory, monkeypatch):
    db = db_session
    cfg = get_settings()
    monkeypatch.setattr(cfg, "default_tenant_id", TENANT)
    monkeypatch.setattr(cfg, "trial_doubao", True)
    title = "KTR1 的电池容量是多少？"
    answer = "KTR1 掌机标称电池容量为 7000 mAh。"
    db.add(
        Candidate(
            id="battery", tenant_id=TENANT, question=title, answer=answer, sources=[], confidence=1
        )
    )
    await db.commit()
    rank = AsyncMock(return_value=[(0.93, title)])
    monkeypatch.setattr(sem, "candidates", rank)
    query = "KTR1电池容量能到多少毫安呢"
    assert not (await plan(db, TENANT, query)).answer
    await decide(db, TENANT, "battery", Decision(action="approve"))
    await db.commit()
    assert (await plan(db, TENANT, query)).answer == answer
    assert (await plan(db, TENANT, "KTR1的电池有多少毫安时")).answer == answer
    assert not (await plan(db, TENANT, "KTR2的电池有多少毫安时")).answer
    lifespan = await plan(db, TENANT, "KTR1的电池寿命多长")
    assert lifespan.decision == "draft" and not lifespan.document and lifespan.score == 0
    assert "老化" in lifespan.answer and "7000" not in lifespan.answer
    assert not (await plan(db, TENANT, "KTR1和KTR2电池一样吗")).answer
    assert (await plan(db, TENANT, query, group=True)).decision == "ignore"
    assert (await plan(db, TENANT, query + "退款")).decision == "human"
    assert not (await plan(db, "unrelated", query)).answer
    assert (await plan(db, TENANT, "KTR2是不是停产了")).decision == "human"
    lab = Trial(Scope("100001", "all"), session_factory)
    for i, text in enumerate([query, "KTR2如果换主板有什么限制"]):
        await lab.accept(
            dict(
                self_id=100001,
                user_id=200002 + i,
                message_type="private",
                sub_type="friend",
                post_type="message",
                message_id=10 + i,
                message=[dict(type="text", data=dict(text=text))],
            )
        )
        await lab.flow.flush_pending()
    turns = list(await db.scalars(select(ConversationTurn).order_by(ConversationTurn.created_at)))
    assert turns[0].ai_draft == answer
    assert "屏幕比例" in turns[1].ai_draft and turns[1].metadata_json["needs_human"]
    assert [d.status for d in await db.scalars(select(ReplyDraft))] == ["draft", "draft"]


@pytest.mark.skipif(
    not (sem.ROOT / "model_quantized.onnx").is_file(), reason="optional local encoder"
)
async def test_local_semantic_variants():
    pytest.importorskip("onnxruntime")
    pytest.importorskip("tokenizers")
    for query, target in [
        ("KT-R2 想升级处理器，可以换板子吗？", "KTR2 能直接更换主板升级到其他芯片吗？"),
        ("KTR2的KOS如何导入已有的游戏文件", "KTR2 到手后怎么把本地游戏导入 KOS？"),
    ]:
        result = await sem.candidates(query, list(ENTRIES))
        assert result and result[0][1] == target

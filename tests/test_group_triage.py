import json
import os

import pytest

from erp_agent.core.config import Settings
from erp_agent.learning.group_triage import classify, parse, safe_line
from erp_agent.learning.pipeline import is_question
from erp_agent.learning.trial_privacy import outbound
from erp_agent.llm import OpenAIProvider


def test_gate_and_product():
    text = "KT-R3 金属版后壳天线会调整么"
    assert is_question(text)
    assert not safe_line("退款并查订单")
    assert not safe_line("电话：13800138000")
    assert not outbound(
        "group_triage", json.dumps({"sender": "foo", "context": [], "messages": ["test"]})
    )
    assert "alice" not in safe_line("屏幕怎么调？alice@example.com")
    rows = [["Q", "KT-R1", "外观结构", text, 3], ["A", "未知", "其他", "猜测", 1]]
    q, a = parse(json.dumps(rows), [], [text, "听说会换"])
    assert q.product == "KT-R3 金属版" and not q.target
    assert a.kind == "R" and not a.target and not a.summary
    with pytest.raises(ValueError):
        parse("[]", [], [text])
    with pytest.raises(ValueError):
        parse('[["approve","未知","其他","",0]]', [], [text])


async def test_model_contract(db_session):
    class Mock:
        async def complete(self, tenant, client, purpose, guide, prompt):
            assert "example.org" not in prompt
            return json.dumps(
                [
                    ["Q", "KT-R1", "系统固件", "固件怎么更新？", 0],
                    ["A", "未知", "系统固件", "先核对型号再更新。", 1],
                ]
            )

    provider = Mock()
    if os.getenv("ERP_TEST_ARK_SYNTHETIC") == "1":
        cfg = Settings(trial_doubao=True)
        provider = OpenAIProvider(db_session, cfg)
    tags = await classify(
        provider,
        "synthetic",
        [],
        ["KT-R1 固件更新前怎么确认型号么？", "更新固件前，在系统设置的设备信息里确认掌机型号。"],
    )
    assert tags[0].kind == "Q" and tags[0].product == "KT-R1"
    assert tags[1].kind == "A" and tags[1].target == 1

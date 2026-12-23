import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import select

from erp_agent.core.config import get_settings
from erp_agent.db.models import Candidate, ConversationTurn, KnowledgeDocument, RawMessage
from erp_agent.learning.desktop import Bubble, Page, extract
from erp_agent.llm import OpenAIProvider


async def test_private_page_dedup_and_gaps(db_session, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_internal_ids", "300003")
    monkeypatch.setattr(cfg, "llm_api_key", "mock")

    async def forbidden(*args):
        raise AssertionError("No external calls")

    monkeypatch.setattr(OpenAIProvider, "complete", forbidden)
    q = Bubble(side="peer", text="掌机固件怎么更新？13800000000")
    a = Bubble(side="own", text="请先核对掌机的型号和固件版本。")

    def page(rows):
        return Page(kind="private", confirmed=True, title="Example", rows=rows)

    for rows in (
        [q, Bubble(side="gap"), a],
        [q, a.model_copy(update={"boundary": True})],
        [q, q, a],
        [q, Bubble(side="own", text="这个掌机今天活动价一百元，请私聊我。")],
    ):
        assert (await extract(db_session, page(rows)))["created"] == 0
    assert (await extract(db_session, page([q, a])))["created"] == 1
    assert (await extract(db_session, page([q, a])))["created"] == 0
    row = (await db_session.scalars(select(Candidate))).one()
    assert row.status == "pending" and "13800000000" not in row.question
    assert "Example" not in json.dumps(row.sources)
    for model in (ConversationTurn, KnowledgeDocument, RawMessage):
        assert not await db_session.scalar(select(model))
    with pytest.raises(ValueError):
        await extract(db_session, page([q, a]).model_copy(update={"title": "300003"}))


async def test_group_speakers(db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "qq_internal_ids", "300003")
    q = Bubble(side="peer", speaker="user1", text="掌机固件怎么更新？")
    a = Bubble(side="peer", speaker="user2", text="固件更新前请先核实机型是否匹配。")
    for speaker in ("", "300003", "user1", "系统通知", "user2"):
        page = Page(
            kind="group",
            confirmed=True,
            title="test",
            rows=[q, a.model_copy(update={"speaker": speaker})],
        )
        assert (await extract(db_session, page))["created"] == int(speaker == "user2")
    row = (await db_session.scalars(select(Candidate))).one()
    assert row.confidence <= 0.5 and "群友回答" in row.sources
    quoted = Bubble(
        side="peer",
        speaker="user3",
        text="请通过系统设置中的升级入口核对版本。",
        quote="其他群友的问题",
    )
    page = Page(kind="group", confirmed=True, title="test", rows=[q, quoted])
    assert not (await extract(db_session, page))["created"]
    quoted.quote = q.text
    assert (await extract(db_session, page))["created"] == 1


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "learn_qq_page.ps1"


async def test_desktop_requires_auth_and_confirmation(api_client, internal_headers, monkeypatch):
    cfg = get_settings()
    url = "/api/v1/learning/desktop"
    data = {"kind": "private", "confirmed": True}
    h = {**internal_headers, "X-Tenant-ID": cfg.default_tenant_id}
    monkeypatch.setattr(cfg, "qq_desktop_nickname", "")
    assert (await api_client.post(url, json=data)).status_code == 401
    assert (await api_client.post(url, headers=h, json=data)).status_code == 403
    data["confirmed"] = False
    assert (await api_client.post(url, headers=h, json=data)).status_code == 422


def test_history_reader_no_ui_actions():
    import re

    code = "\n".join(
        line.lower()
        for line in SCRIPT.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    assert not re.search(
        r"setvalue|clipboard|setfocus|sendkeys|mouse_event|dllimport|start-process|setforegroundwindow|\.invoke\(|https?://|scrollpattern",
        code,
    )
    assert "$page.anchor -cne $check.anchor" in code


@pytest.mark.skipif(sys.platform != "win32" or not shutil.which("pwsh"), reason="Windows UIA")
def test_read_only_bubbles():
    code = r"""
. .\scripts\learn_qq_page.ps1 -AccountNickname Test -Kind private -FunctionsOnly
function New-Row($class,$items=@()){
    $obj=[pscustomobject]@{Current=[pscustomobject]@{
        ClassName=$class;Name='synthetic';ControlType=[System.Windows.Automation.ControlType]::Text;IsOffscreen=$false
    };items=$items}
    $obj|Add-Member ScriptMethod FindAll { $this.items }
    $obj
}
$frame=New-Row 'message-container message-container--self'
$bubble=New-Row 'msg-content-container container--self' @((New-Row ''))
$row=New-Row 'message' @($frame,$bubble)
Read-HistoryRow $row | ConvertTo-Json -Compress
$frame.Current.ClassName='message-container'
Read-HistoryRow $row | ConvertTo-Json -Compress
$bubble.Current.ClassName='msg-content-container container--others'
Read-HistoryRow $row | ConvertTo-Json -Compress
$Kind='group'
Read-HistoryRow $row | ConvertTo-Json -Compress
"""
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", code],
        cwd=SCRIPT.parents[1],
        capture_output=True,
        check=True,
        timeout=20,
    )
    assert [json.loads(line)["side"] for line in result.stdout.splitlines()] == [
        "own",
        "gap",
        "peer",
        "gap",
    ]

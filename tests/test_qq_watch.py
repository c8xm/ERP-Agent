import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from erp_agent.core.config import get_settings
from erp_agent.llm import OpenAIProvider

BASE = "/api/v1/channels/uia/watch"
VIEW = "a" * 32
OWNER = "100001"
PEER = "200002"


async def test_watch(api_client, internal_headers, monkeypatch):
    cfg = get_settings()
    headers = {**internal_headers, "X-Tenant-ID": cfg.default_tenant_id}
    monkeypatch.setattr(cfg, "qq_internal_ids", "300003")
    monkeypatch.setattr(cfg, "qq_system_ids", "400004")
    monkeypatch.setattr(cfg, "llm_api_key", "mock")
    calls = []

    async def complete(self, tenant, client, purpose, system, prompt):
        calls.append((client, prompt))
        return "请问是哪款掌机，开机时有什么反应？"

    monkeypatch.setattr(OpenAIProvider, "complete", complete)

    async def post(path, **data):
        return await api_client.post(BASE + "/" + path, json=data, headers=headers)

    assert (await api_client.get(BASE)).status_code == 401
    assert (await api_client.get(BASE, headers=internal_headers)).status_code == 403
    assert (await post("bind", view=VIEW, self_id=OWNER, peer=PEER)).status_code == 409
    assert not (await post("heartbeat", view=VIEW, state="ready")).json()["grant"]
    for peer in ["300003", "400004", OWNER]:
        assert (await post("bind", view=VIEW, self_id=OWNER, peer=peer)).status_code == 403
    assert (await post("bind", view=VIEW, self_id=OWNER, peer=PEER)).json()["bound"]
    grant = (await post("heartbeat", view=VIEW, state="ready")).json()["grant"]
    event = dict(
        view=VIEW, grant=grant, message_id="c" * 32, own=False, text="掌机黑屏，电话 13800000000"
    )
    assert (await post("change", **event)).json()["status"] == "draft"
    assert (await post("change", **event)).json()["status"] == "duplicate"
    assert calls == [(PEER, "设备型号和开机时的现象")]
    drafts = (await api_client.get("/api/v1/drafts", headers=headers)).json()
    assert len(drafts) == 1 and drafts[0]["adapter"] == "qq_uia"
    assert drafts[0]["status"] == "draft" and "13800000000" not in drafts[0]["question"]
    assert (await post("change", view=VIEW, grant=grant, message_id="d" * 32, own=True)).json()[
        "status"
    ] == "human_takeover_activated"
    event["message_id"] = "e" * 32
    assert (await post("change", **event)).json()["status"] == "silenced"
    await post("heartbeat", view="f" * 32, state="ready")
    assert (await post("change", **event)).status_code == 409
    assert not (await api_client.get(BASE, headers=headers)).json()["bound"]
    await post("heartbeat", view=VIEW, state="ready")
    await post("bind", view=VIEW, self_id=OWNER, peer=PEER)
    assert (await post("change", **event)).status_code == 409
    assert not (await post("stop")).json()["bound"]
    assert len(calls) == 1


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "watch_qq_private.ps1"


def test_no_desktop_control():
    import re

    code = "\n".join(
        line
        for line in SCRIPT.read_text(encoding="utf-8").lower().splitlines()
        if not line.lstrip().startswith("#")
    )
    assert not re.search(
        r"setvalue|clipboard|setfocus|sendkeys|sendinput|mouse_event|dllimport|start-process|setforegroundwindow|invokePattern|\.invoke\(",
        code,
        re.I,
    )
    assert code.count("http://") == 1 and "http://127.0.0.1:8000/api/v1/channels/uia/watch/" in code
    assert "verticalscrollpercent -ne 100" in code


@pytest.mark.skipif(sys.platform != "win32" or not shutil.which("pwsh"), reason="PowerShell 7 UIA")
def test_watch_delta():
    code = r"""
. .\scripts\watch_qq_private.ps1 -AccountNickname Test -FunctionsOnly
function New-Element($id,$class,$nodes=@()){
    $obj=[pscustomobject]@{id=$id;children=$nodes;Current=[pscustomobject]@{
        Name="synthetic";ClassName=$class;IsOffscreen=$false;ControlType=[System.Windows.Automation.ControlType]::Text
    }}
    $obj | Add-Member ScriptMethod GetRuntimeId { @(17,$this.id) }
    $obj | Add-Member ScriptMethod FindAll { $this.children }
    $obj
}
$first=New-Element 1 'message'
$bubble=New-Element 2 'msg-content-container container--others' @((New-Element 3 ''))
$peer=New-Element 4 'message' @((New-Element 5 'message-container'),$bubble)
$own=New-Element 6 'message' @((New-Element 7 'message-container message-container--self'))
Get-Delta @($first,$peer,$own) '17.1' | ConvertTo-Json -Depth 4 -Compress
Get-Delta @($first,$peer,$own) '17.6' | ConvertTo-Json -Depth 4 -Compress
Get-Delta @($first,$peer,$own) '17.8' | ConvertTo-Json -Depth 4 -Compress
$bubble.Current.ClassName+=' mix-message__container--pic'
Get-Delta @($first,$peer) '17.1' | ConvertTo-Json -Depth 4 -Compress
"""
    r = subprocess.run(
        ["pwsh", "-NonInteractive", "-NoProfile", "-Command", code],
        cwd=SCRIPT.parents[1],
        capture_output=True,
        timeout=20,
        check=True,
    )
    new, unchanged, lost, image = map(json.loads, r.stdout.splitlines())
    assert new["changes"] == [{"own": False, "text": "synthetic"}, {"own": True, "text": ""}]
    assert unchanged["changes"] == []
    assert lost["reset"]
    assert image["changes"] == [{"unsupported": True}]

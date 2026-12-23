"""The diagnostic must never operate QQ or emit UI data."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "inspect_qq_uia.ps1"


def test_inspector_has_only_read_only_calls():
    import re

    code = SCRIPT.read_text(encoding="utf-8-sig").lower()
    assert set(re.findall(r"(?:\.|::)(\w+)\(", code)) == {
        "findfirst",
        "findall",
        "fromhandle",
        "getcurrentpropertyvalue",
        "new",
    }
    assert code.count(".current.name") == 2
    assert ".current.value" not in code
    assert not re.search(
        r"(?i)invoke-|start-process|add-content|out-file|clipboard|set-|sendkeys|dllimport|https?://|\.env\b",
        "\n".join(line for line in code.splitlines() if not line.strip().startswith("#")),
    )


@pytest.mark.skipif(
    sys.platform != "win32" or not shutil.which("pwsh"), reason="Windows PowerShell 7"
)
def test_synthetic_qq_layout():
    # Shadow process discovery before loading the functions. No real desktop is inspected.
    code = r"""
function Get-Process { param($Name, $ErrorAction) }
. .\scripts\inspect_qq_uia.ps1 -AccountNickname 'fake'
function New-Node($class, $children = @(), $label = 'PRIVATE-CANARY') {
    $item = [pscustomobject]@{
        Current = [pscustomobject]@{
            ClassName = $class; ControlType = [System.Windows.Automation.ControlType]::Button
            Name = $label; AutomationId = ''; IsOffscreen = $false
        }
        Children = $children
    }
    $item | Add-Member ScriptMethod FindAll { $this.Children }
    $item | Add-Member ScriptMethod FindFirst { $true }
    $item | Add-Member ScriptMethod GetCurrentPropertyValue {
        $args[0] -eq [System.Windows.Automation.AutomationElement]::IsTextPatternAvailableProperty
    }
    $item
}
$toolbar = New-Node 'func-bar-top' @(
    New-Node 'icon-item' @() '发起群聊'
    New-Node 'icon-item' @() '远程协助'
)
$nodes = @(
    New-Node 'recent-contact-list'
    New-Node 'recent-contact-item--selected'
    New-Node 'chat-header__contact-name'
    New-Node 'list-wrap chat-msg-area__vlist' @(
        New-Node 'message'
        New-Node 'msg-content-container container--self'
        New-Node 'msg-content-container container--others'
    )
    $toolbar
    New-Node 'msg-input' @(New-Node 'ProseMirror ExEditor-qq-msg-editor is-empty')
)
Measure-QQLayout $nodes | ConvertTo-Json -Compress
Measure-QQLayout ($nodes + $nodes) | ConvertTo-Json -Compress
$toolbar.Children = @()
Measure-QQLayout $nodes | ConvertTo-Json -Compress
"""
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", code],
        cwd=SCRIPT.parents[1],
        capture_output=True,
        timeout=20,
        check=True,
    )
    assert b"PRIVATE-CANARY" not in result.stdout + result.stderr
    missing, layout, duplicate, unknown = map(json.loads, result.stdout.splitlines())
    assert missing["status"] == "account_missing_or_ambiguous"
    assert layout["status"] == "private_layout_observed"
    assert layout["editor_text_pattern"] and not layout["editor_value_pattern"]
    assert layout["editor_empty_marker"] and not layout["row_has_automation_id"]
    assert duplicate["status"] == "missing_or_ambiguous"
    assert unknown["status"] == "private_layout_unconfirmed"

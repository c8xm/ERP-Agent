import runpy
from pathlib import Path

import pytest

from erp_agent.core.config import get_settings


def test_local_only_supervisor(monkeypatch):
    host = runpy.run_path(str(Path(__file__).parents[1] / "scripts/service_host.py"))
    cfg = get_settings()
    commands = host["commands"]
    paths = dict(node="node", pwsh="pwsh")
    specs = commands(cfg, paths)
    for k in ("api", "web"):
        assert "127.0.0.1" in specs[k][2]
    assert "-FillDraft" not in specs["watch"][2]
    monkeypatch.setattr(cfg, "auto_reply_enabled", True)
    with pytest.raises(ValueError):
        commands(cfg, paths)

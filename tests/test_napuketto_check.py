import runpy
from pathlib import Path

from erp_agent.core.config import get_settings

check = runpy.run_path(str(Path(__file__).parents[1] / "scripts/check_napuketto.py"))


def test_runtime_floor():
    for v in ("v22.21.0", "24.10.99", "v24.11.0-rc.1", "missing"):
        assert not check["supported"](v)
    for v in ("v24.11.0", "25.1.0"):
        assert check["supported"](v)


def test_draft_flags_are_independent_of_license(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "onebot_webhook_secret", "fixture-not-for-display")
    result = check["assess"]("24.11.0", "AMD64", cfg)
    assert "fixture-not-for-display" not in str(result)
    assert result["draft_only"] and result["same_account_coexistence"] == "not_tested"
    assert result["platform_authorization"] == "requires_manual_verification"
    monkeypatch.setattr(cfg, "auto_reply_enabled", True)
    assert not check["assess"]("24.11.0", "AMD64", cfg)["draft_only"]

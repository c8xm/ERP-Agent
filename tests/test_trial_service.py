import httpx
from scripts import nap_trial


def test_template_has_no_action_servers(tmp_path, monkeypatch):
    template = nap_trial.LAB.parents[1] / "docs/nap-trial/napuketto.toml.example"
    body = template.read_text(encoding="utf-8-sig").replace("TEST_ACCOUNT", "100001")
    monkeypatch.setattr(nap_trial, "LAB", tmp_path)
    (tmp_path / "napuketto.toml").write_text(body, encoding="utf-8")
    (tmp_path / "scope.toml").write_text('mode="test"', encoding="utf-8")
    assert nap_trial.configuration().account == "100001"


async def test_local_trial_has_no_egress_or_channels(monkeypatch, tmp_path):
    cfg = nap_trial.get_settings().model_copy()
    monkeypatch.setattr(nap_trial, "get_settings", lambda: cfg)
    monkeypatch.setattr(nap_trial, "LAB", tmp_path)
    cfg.llm_api_key = "synthetic"
    cfg.embedding_provider = "remote"
    app = nap_trial.make_app()
    assert not cfg.llm_api_key and cfg.embedding_provider == "deterministic"
    assert not cfg.onebot_api_url and not cfg.qq_official_enabled
    assert cfg.database_url.endswith("/trial.db")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        for path in (
            "reviews",
            "drafts",
            "product-gaps",
            "product-gaps/demands",
            "trial-health",
            "ark-health",
            "reply-preview",
            "trial-health/qr",
        ):
            assert (await c.get("/api/v1/" + path)).status_code == 401
        assert (await c.post("/api/v1/trial-health/relogin")).status_code == 401
        for path in ("channels/onebot/events", "learning/desktop", "mcp"):
            assert (await c.post("/api/v1/" + path)).status_code == 404

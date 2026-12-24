import httpx
from scripts import nap_trial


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
        for path in ("reviews", "drafts"):
            assert (await c.get("/api/v1/" + path)).status_code == 401
        for path in ("channels/onebot/events", "learning/desktop", "mcp"):
            assert (await c.post("/api/v1/" + path)).status_code == 404

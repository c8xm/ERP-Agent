from fastapi.testclient import TestClient

from erp_agent.api.main import create_app
from erp_agent.core.config import get_settings
from erp_agent.db import session


def test_local_service(tmp_path, monkeypatch):
    monkeypatch.setattr(session, "_engine", None)
    monkeypatch.setattr(session, "_session_factory", None)
    db = tmp_path / "data" / "service.db"
    cfg = get_settings()
    monkeypatch.setattr(cfg, "database_url", "sqlite+aiosqlite:///" + db.as_posix())
    with TestClient(create_app()) as client:
        response = client.get(
            "/api/v1/drafts/metrics", headers={"X-Internal-API-Key": cfg.internal_api_key}
        )
        assert response.status_code == 200
        assert response.json()["mode"] == "draft"
        assert db.exists()
        client.portal.call(session.get_engine().dispose)

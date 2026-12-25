import time
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import FastAPI
from scripts.recover_group import reconcile

from erp_agent.api.deps import require_internal_auth
from erp_agent.channels.nap_health import TrialHealth, classify
from erp_agent.channels.nap_lab import Scope
from erp_agent.core.config import get_settings


def test_real_status():
    data = dict(nap=True, login=100, last=190, logout=0, external=0)
    assert classify(data, 1, 200) == "suspect"
    assert classify(data, 2, 260) == "offline"
    data["external"] = 1
    assert classify(data, 0, 200) == "receiving"
    assert classify(data, 0, 800) == "connected_idle"
    assert classify(dict(data, logout=195), 0, 200) == "offline"
    assert classify(dict(qr=True), 0, 200) == "scan"
    assert classify({}, 0, 200) == "unknown"
    assert classify(dict(nap=False), 0, 200) == "stopped"


async def test_health_api(tmp_path, monkeypatch):
    h = TrialHealth(tmp_path, lambda: Scope("100001", "all"))
    logged = dict(nap=True, counter=True, login=1, last=time.time(), logout=0, external=1)
    calls = []
    monkeypatch.setattr(h, "sample", lambda: logged.copy())
    monkeypatch.setattr(h, "docker", lambda *args: calls.append(args))
    app = FastAPI()
    app.include_router(h.router())
    app.dependency_overrides[require_internal_auth] = lambda: None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://local/trial-health/",
        headers={"X-Tenant-ID": "nap-trial"},
    ) as c:
        await h.refresh()
        assert (await c.get("/trial-health", headers={"X-Tenant-ID": "other"})).status_code == 404
        assert (await c.post("relogin")).status_code == 409
        assert (await c.get("qr")).status_code == 404
        h.value.update(state="offline")
        assert (await c.post("relogin")).status_code == 409 and not calls
        logged["external"] = 0
        h.misses = 2
        assert (await c.post("relogin")).status_code == 200
        assert calls == [("restart", "nap")]
        assert (await c.post("relogin")).status_code == 409
        path = tmp_path / "state" / "100001" / "cache" / "qr" / "qrcode.png"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(200))
        assert (await c.get("qr")).headers["cache-control"] == "no-store"


def test_login_sync():
    cfg = get_settings()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    args = (Scope("100001", "all"), cfg, now, now + timedelta(minutes=1))
    line = "[2026-01-01T00:00:02.000Z] 接收 <- 群聊 [群600006] [用户200002]： "
    lines = [line + t for t in ("旧内容", "旧记录", "新问题", "新回答")]
    _, old = reconcile(lines[1:2], [], *args)
    old[0].sent_at = old[0].created_at = now - timedelta(hours=1)
    counts, new = reconcile(lines, old, *args, login_sync=True)
    assert counts["prior_history"] == 2 and len(new) == 2
    assert new[0].conversation_key != old[0].conversation_key
    for r in new:
        r.created_at = now
    assert not reconcile(lines, old + new, *args, login_sync=True)[1]

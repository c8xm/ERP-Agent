import pytest
from sqlalchemy import select

from erp_agent.core.config import get_settings
from erp_agent.db.models import Candidate, ConversationTurn


@pytest.mark.parametrize("kind", ["private", "group"])
async def test_continuous_scope(kind, api_client, internal_headers, db_session, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "qq_internal_ids", "300003,300004")
    headers = {**internal_headers, "X-Tenant-ID": cfg.default_tenant_id}

    async def post(endpoint, **data):
        return await api_client.post(
            "/api/v1/channels/uia/watch/study/" + endpoint, json=data, headers=headers
        )

    # A newly started worker first sends its main heartbeat.
    await api_client.post(
        "/api/v1/channels/uia/watch/heartbeat", headers=headers, json={"state": "no_private"}
    )
    pulse = dict(view="a" * 32, kind=kind)
    assert (await post("pulse", **pulse)).json()["grant"] is None
    info = dict(view=pulse["view"], self_id="100001", peer="200002")
    if kind == "group":
        assert (await post("start", **info)).status_code == 403
    assert (await post("start", **info, aliases="staff1,staff2")).json()["learning"]
    grant = (await post("pulse", **pulse)).json()["grant"]
    page = dict(
        **pulse,
        grant=grant,
        confirmed=True,
        title="Demo",
        rows=[
            dict(side="peer", speaker="customer", text="摇杆怎么校准？"),
            dict(
                side="peer" if kind == "group" else "own",
                speaker="staff1",
                text="请在系统设置里查找摇杆校准功能。",
            ),
        ],
    )
    assert (await post("page", **page)).json()["created"] == 0
    page["rows"][1]["speaker"] = "other"
    assert (await post("page", **page)).json()["created"] == 1
    assert (await post("page", **page)).json()["created"] == 0
    await post("pulse", view="b" * 32, kind=kind)
    assert (await post("page", **page)).status_code == 409
    assert (await db_session.scalars(select(Candidate))).one().status == "pending"
    assert not await db_session.scalar(select(ConversationTurn))

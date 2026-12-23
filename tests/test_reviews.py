from erp_agent.db.models import Candidate
from erp_agent.learning.rag_store import KnowledgeRAGStore


async def test_version_restore(api_client, internal_headers, db_session):
    url = "/api/v1/reviews"
    tenant = "tenant_alpha"
    for key in ["first", "second", "rejected"]:
        db_session.add(
            Candidate(
                tenant_id=tenant,
                id=key,
                question="掌机质保多久",
                answer=f"请查阅产品官方质保说明 {key}",
                confidence=0.8,
            )
        )
    await db_session.commit()
    assert (await api_client.get(url)).status_code == 401
    assert (await api_client.get(url + "/excel", headers=internal_headers)).content.startswith(
        b"PK"
    )

    async def post(path, action="approve"):
        return await api_client.post(url + path, headers=internal_headers, json={"action": action})

    first = (await post("/first")).json()
    assert (await post("/first")).status_code == 409
    assert (await post("/second")).json()["version"] == 2
    assert (await post("/rejected", "reject")).json()["status"] == "rejected"
    assert (await post("/versions/" + first["id"] + "/restore")).json()["version"] == 3
    hits = await KnowledgeRAGStore(db_session).search(tenant, "掌机质保多久")
    assert len(hits) == 1 and "first" in hits[0].content

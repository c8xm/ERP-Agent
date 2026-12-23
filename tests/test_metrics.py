async def test_empty_metrics(api_client, internal_headers):
    result = await api_client.get("/api/v1/drafts/metrics", headers=internal_headers)
    assert result.status_code == 200
    assert result.json()["auto"] == 0
    assert result.json()["unanswered"] == []

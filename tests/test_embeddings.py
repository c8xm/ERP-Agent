import httpx
import pytest

from erp_agent.core.config import Settings
from erp_agent.learning.embeddings import Encoder


@pytest.mark.parametrize("provider", ["doubao", "openai"])
async def test_remote_encoder(provider):
    def handler(request):
        assert b"13800000000" not in request.content
        data = {"embedding": [0.0, 1.0]}
        return httpx.Response(200, json={"data": data if provider == "doubao" else [data]})

    cfg = Settings(
        embedding_provider=provider, embedding_base_url="https://example.test", embedding_dim=2
    )
    enc = Encoder(cfg, httpx.MockTransport(handler))
    assert await enc.embed("测试 13800000000") == [0, 1]
    cfg.embedding_dim = 3
    with pytest.raises(ValueError):
        await enc.embed("test")

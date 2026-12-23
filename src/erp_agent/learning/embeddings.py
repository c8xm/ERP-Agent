"""Interchangeable local and remote dense encoders. No implicit model downloads."""

import asyncio
import math
from functools import lru_cache
from typing import Protocol

import httpx

from erp_agent.core.config import Settings
from erp_agent.learning.pii_redactor import redact_pii


class EmbeddingProvider(Protocol):
    async def embed(self, text: str) -> list[float]: ...


@lru_cache(maxsize=1)
def local_model(name: str):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(name, local_files_only=True, trust_remote_code=False)


class Encoder:
    def __init__(self, cfg: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self.transport = transport
        self.key = f"{cfg.embedding_provider}:{cfg.embedding_model}:{cfg.embedding_dim}"

    async def embed(self, text: str) -> list[float]:
        c = self.cfg
        clean = redact_pii(text).redacted_text
        if c.embedding_provider == "deterministic":
            from erp_agent.learning.rag_store import compute_deterministic_embedding

            return compute_deterministic_embedding(clean, dim=c.embedding_dim)
        if c.embedding_provider == "local_bge":
            vec = await asyncio.to_thread(
                lambda: local_model(c.embedding_model).encode(clean).tolist()
            )
        elif c.embedding_provider in {"doubao", "openai"} and c.embedding_base_url:
            ark = c.embedding_provider == "doubao"
            endpoint = "/embeddings/multimodal" if ark else "/embeddings"
            headers = (
                {"Authorization": "Bearer " + c.embedding_api_key} if c.embedding_api_key else {}
            )
            async with httpx.AsyncClient(timeout=20, transport=self.transport) as client:
                res = await client.post(
                    c.embedding_base_url.rstrip("/") + endpoint,
                    headers=headers,
                    json={
                        "model": c.embedding_model,
                        "input": [{"type": "text", "text": clean}] if ark else clean,
                    },
                )
                res.raise_for_status()
                data = res.json()["data"]
                vec = (data[0] if isinstance(data, list) else data)["embedding"]
        else:
            raise ValueError("Configure EMBEDDING_PROVIDER and EMBEDDING_BASE_URL")
        if len(vec) != c.embedding_dim or not all(math.isfinite(v) for v in vec):
            raise ValueError("Embedding dimension or value mismatch")
        return vec

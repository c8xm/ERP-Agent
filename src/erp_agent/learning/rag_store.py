"""Tenant-isolated retrieval over model-specific dense vectors and lexical evidence."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.core.config import get_settings
from erp_agent.db.models import KnowledgeDocument, KnowledgeEmbedding
from erp_agent.learning.embeddings import Encoder
from erp_agent.learning.faq import compatible, intent
from erp_agent.learning.pii_redactor import redact_pii

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+")


def compute_deterministic_embedding(content: str, *, dim: int = 256) -> list[float]:
    """Character-ngram + word-token hashed projection into an L2-normalized vector.

    Works seamlessly for both Chinese & English text without requiring external
    embedding API calls in local dev/CI; can be swapped for OpenAI-compatible
    embeddings in production via `embed_text()`.
    """
    vec = [0.0] * dim
    normalized = content.lower().strip()
    tokens = _TOKEN_RE.findall(normalized)

    features: list[str] = list(tokens)
    # Add bigrams for strong phrase matching in Chinese & English
    for i in range(len(tokens) - 1):
        features.append(f"{tokens[i]}::{tokens[i + 1]}")

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


@dataclass(frozen=True)
class KnowledgeHit:
    id: str
    title: str
    content: str
    category: str
    source_type: str
    score: float


class KnowledgeRAGStore:
    """Versioned dense indexes shared by PostgreSQL and SQLite."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.encoder = Encoder(get_settings())

    async def index(self, doc: KnowledgeDocument) -> None:
        vec = await self.encoder.embed(f"{doc.title}\n{doc.content}")
        await self._session.merge(
            KnowledgeEmbedding(
                document_id=doc.id,
                tenant_id=doc.tenant_id,
                model_key=self.encoder.key,
                content_hash=doc.content_hash,
                vector=vec,
            )
        )

    async def reindex(self, tenant: str) -> int:
        docs = (
            await self._session.scalars(
                select(KnowledgeDocument).where(
                    KnowledgeDocument.tenant_id == tenant,
                    KnowledgeDocument.is_active.is_(True),
                    KnowledgeDocument.source_type.in_(("manual", "approved")),
                )
            )
        ).all()
        for doc in docs:
            await self.index(doc)
        await self._session.commit()
        return len(docs)

    async def upsert_document(
        self,
        tenant_id: str,
        *,
        title: str,
        content: str,
        category: str = "faq",
        source_type: str = "manual",
        source_ref: str | None = None,
        auto_commit: bool = True,
    ) -> KnowledgeDocument:
        # Always enforce PII redaction before writing to RAG
        redacted_title = redact_pii(title).redacted_text.strip()
        redacted_content = redact_pii(content).redacted_text.strip()
        content_hash = hashlib.sha256(
            f"{category}:{redacted_title}\n{redacted_content}".encode()
        ).hexdigest()

        existing = await self._session.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.tenant_id == tenant_id,
                KnowledgeDocument.content_hash == content_hash,
            )
        )
        if existing is not None:
            return existing

        doc = KnowledgeDocument(
            tenant_id=tenant_id,
            title=redacted_title,
            content=redacted_content,
            category=category,
            source_type=source_type,
            source_ref=source_ref,
            content_hash=content_hash,
            embedding_json=[],
            is_active=True,
        )
        self._session.add(doc)
        await self._session.flush()

        await self.index(doc)
        if auto_commit:
            await self._session.commit()
            await self._session.refresh(doc)
        return doc

    async def search(
        self,
        tenant_id: str,
        query: str,
        *,
        category: str | None = None,
        top_k: int = 5,
        min_score: float = 0.05,
    ) -> list[KnowledgeHit]:
        stmt = select(KnowledgeDocument).where(
            KnowledgeDocument.tenant_id == tenant_id,
            KnowledgeDocument.source_type.in_(("manual", "approved")),
            KnowledgeDocument.is_active.is_(True),
        )
        if category:
            stmt = stmt.where(KnowledgeDocument.category == category)
        if target := intent(query):
            matches = [
                doc for doc in await self._session.scalars(stmt) if intent(doc.title) == target
            ]
            if len(matches) != 1 or top_k <= 0 or min_score > 1:
                return []
            doc = matches[0]
            return [
                KnowledgeHit(doc.id, doc.title, doc.content, doc.category, doc.source_type, 1.0)
            ]
        try:
            query_vec = await self.encoder.embed(query)
        except (
            httpx.HTTPError,
            ImportError,
            ValueError,
            RuntimeError,
            OSError,
            KeyError,
            IndexError,
        ):
            return []

        stmt = stmt.outerjoin(
            KnowledgeEmbedding,
            (KnowledgeEmbedding.document_id == KnowledgeDocument.id)
            & (KnowledgeEmbedding.content_hash == KnowledgeDocument.content_hash)
            & (KnowledgeEmbedding.model_key == self.encoder.key),
        ).add_columns(KnowledgeEmbedding.vector)
        docs = (await self._session.execute(stmt)).all()
        scored: list[KnowledgeHit] = []
        q_lower = query.lower().strip()
        for doc, vector in docs:
            if not compatible(query, doc.title):
                continue
            if vector is None:
                if get_settings().embedding_provider != "deterministic":
                    continue
                vector = doc.embedding_json
            sim = cosine_similarity(query_vec, list(vector or []))
            # Mild lexical boost when query substring appears directly
            if q_lower and (q_lower in doc.title.lower() or q_lower in doc.content.lower()):
                sim = min(1.0, sim + 0.25)
            if q_lower == doc.title.lower().strip():
                sim = 1.0
            if sim >= min_score:
                scored.append(
                    KnowledgeHit(
                        id=doc.id,
                        title=doc.title,
                        content=doc.content,
                        category=doc.category,
                        source_type=doc.source_type,
                        score=round(sim, 4),
                    )
                )

        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:top_k]

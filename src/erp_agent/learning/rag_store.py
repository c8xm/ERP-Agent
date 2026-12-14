"""Multi-tenant static knowledge RAG store (pgvector + deterministic cosine fallback)."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.core.config import get_settings
from erp_agent.db.models import KnowledgeDocument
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
    """Tenant-isolated static knowledge store supporting PostgreSQL pgvector & SQLite."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._dim = get_settings().embedding_dim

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

        embedding = compute_deterministic_embedding(
            f"{redacted_title}\n{redacted_content}", dim=self._dim
        )
        doc = KnowledgeDocument(
            tenant_id=tenant_id,
            title=redacted_title,
            content=redacted_content,
            category=category,
            source_type=source_type,
            source_ref=source_ref,
            content_hash=content_hash,
            embedding_json=embedding,
            is_active=True,
        )
        self._session.add(doc)
        await self._session.flush()

        # Sync native pgvector column when running on PostgreSQL
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            vec_literal = "[" + ",".join(f"{x:.6f}" for x in embedding) + "]"
            await self._session.execute(
                text(
                    "UPDATE knowledge_documents SET embedding = CAST(:vec AS vector) "
                    "WHERE id = :doc_id AND tenant_id = :tenant_id"
                ),
                {"vec": vec_literal, "doc_id": doc.id, "tenant_id": tenant_id},
            )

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
        query_vec = compute_deterministic_embedding(query, dim=self._dim)

        stmt = select(KnowledgeDocument).where(
            KnowledgeDocument.tenant_id == tenant_id,
            KnowledgeDocument.is_active.is_(True),
        )
        if category:
            stmt = stmt.where(KnowledgeDocument.category == category)

        docs = (await self._session.scalars(stmt)).all()
        scored: list[KnowledgeHit] = []
        q_lower = query.lower().strip()
        for doc in docs:
            sim = cosine_similarity(query_vec, list(doc.embedding_json or []))
            # Mild lexical boost when query substring appears directly
            if q_lower and (q_lower in doc.title.lower() or q_lower in doc.content.lower()):
                sim = min(1.0, sim + 0.25)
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

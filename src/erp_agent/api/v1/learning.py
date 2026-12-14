"""Static RAG knowledge base and offline self-learning batch endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.db.session import get_db_session
from erp_agent.learning.pipeline import SelfLearningPipeline
from erp_agent.learning.rag_store import KnowledgeRAGStore

router = APIRouter(tags=["knowledge-and-learning"])


class KnowledgeUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)
    category: str = Field(default="faq", min_length=1, max_length=64)


class KnowledgeDocumentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    title: str
    content: str
    category: str
    source_type: str


class KnowledgeSearchHitResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    content: str
    category: str
    source_type: str
    score: float


class LearningRunResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    scanned_turns: int
    learned_docs: int
    skipped_dynamic: int
    skipped_empty: int
    redactions_applied: int


@router.post(
    "/knowledge/documents",
    response_model=KnowledgeDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_internal_auth)],
)
async def upsert_knowledge_document(
    req: KnowledgeUpsertRequest,
    tenant_id: str = Depends(get_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> KnowledgeDocumentResponse:
    store = KnowledgeRAGStore(session)
    doc = await store.upsert_document(
        tenant_id,
        title=req.title,
        content=req.content,
        category=req.category,
        source_type="manual",
    )
    return KnowledgeDocumentResponse(
        id=doc.id,
        tenant_id=doc.tenant_id,
        title=doc.title,
        content=doc.content,
        category=doc.category,
        source_type=doc.source_type,
    )


@router.get("/knowledge/search", response_model=list[KnowledgeSearchHitResponse])
async def search_knowledge(
    query: str = Query(min_length=1, max_length=256),
    category: str | None = Query(default=None, max_length=64),
    top_k: int = Query(default=5, ge=1, le=20),
    tenant_id: str = Depends(get_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> list[KnowledgeSearchHitResponse]:
    store = KnowledgeRAGStore(session)
    hits = await store.search(tenant_id, query, category=category, top_k=top_k)
    return [
        KnowledgeSearchHitResponse(
            id=h.id,
            title=h.title,
            content=h.content,
            category=h.category,
            source_type=h.source_type,
            score=h.score,
        )
        for h in hits
    ]


@router.post(
    "/learning/run",
    response_model=LearningRunResponse,
    dependencies=[Depends(require_internal_auth)],
)
async def run_offline_learning(
    limit: int = Query(default=100, ge=1, le=500),
    tenant_id: str = Depends(get_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> LearningRunResponse:
    pipeline = SelfLearningPipeline(session)
    report = await pipeline.run_batch(tenant_id, limit=limit)
    return LearningRunResponse(
        tenant_id=report.tenant_id,
        scanned_turns=report.scanned_turns,
        learned_docs=report.learned_docs,
        skipped_dynamic=report.skipped_dynamic,
        skipped_empty=report.skipped_empty,
        redactions_applied=report.redactions_applied,
    )

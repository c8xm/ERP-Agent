"""Static RAG knowledge base review/audit CRUD and offline self-learning endpoints."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.core.exceptions import NotFoundError
from erp_agent.db.models import KnowledgeDocument
from erp_agent.db.session import get_db_session
from erp_agent.learning.pii_redactor import redact_pii
from erp_agent.learning.pipeline import SelfLearningPipeline
from erp_agent.learning.rag_store import KnowledgeRAGStore

router = APIRouter(tags=["knowledge-and-learning"])
PROJECT_ROOT = Path(__file__).resolve().parents[4]


class HistoryRequest(BaseModel):
    self_id: str = Field(pattern=r"^[1-9][0-9]{4,11}$")


class DesktopRequest(BaseModel):
    kind: Literal["private", "group"]
    confirmed: Literal[True]


@router.post("/learning/desktop", dependencies=[Depends(require_internal_auth)])
async def desktop_page(data: DesktopRequest, tenant: str = Depends(get_tenant_id)):
    from erp_agent.core.config import get_settings

    cfg = get_settings()
    if (
        tenant != cfg.default_tenant_id
        or not cfg.learning_enabled
        or not cfg.qq_internal_ids
        or not cfg.qq_desktop_nickname
        or cfg.qq_desktop_nickname.startswith("-")
        or cfg.internal_api_key == "dev-internal-ops-key"
    ):
        raise HTTPException(403, "Configure the authorized local QQ account")
    exe = shutil.which("pwsh.exe")
    if sys.platform != "win32" or not exe:
        raise HTTPException(503, "PowerShell 7 required")
    root = PROJECT_ROOT
    try:
        result = await asyncio.to_thread(
            subprocess.run,
            [
                exe,
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(root / "scripts" / "learn_qq_page.ps1"),
                "-AccountNickname",
                cfg.qq_desktop_nickname,
                "-Kind",
                data.kind,
                "-ConfirmedCustomerPage",
            ],
            cwd=root,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=35,
        )
        counts = json.loads(result.stdout)
        return {k: int(counts[k]) for k in ("rows", "usable", "paired", "created", "filtered")}
    except (subprocess.SubprocessError, OSError, ValueError, TypeError, KeyError):
        raise HTTPException(409, "QQ page changed or unavailable") from None


@router.post("/learning/history", dependencies=[Depends(require_internal_auth)])
async def history(
    data: HistoryRequest,
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
):
    from erp_agent.channels.ingestion import ids
    from erp_agent.core.config import get_settings
    from erp_agent.learning.history import import_history

    cfg = get_settings()
    if (
        tenant != cfg.default_tenant_id
        or not cfg.learning_enabled
        or not ids(cfg.qq_internal_ids)
        or data.self_id in ids(cfg.qq_internal_ids) | ids(cfg.qq_system_ids)
        or (ids(cfg.qq_self_ids) and data.self_id not in ids(cfg.qq_self_ids))
    ):
        raise HTTPException(403, "History import not allowed")
    return await import_history(db, tenant, data.self_id)


class KnowledgeUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)
    category: str = Field(default="faq", min_length=1, max_length=64)


class KnowledgeUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    content: str | None = Field(default=None, min_length=1)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    is_active: bool | None = None


class KnowledgeDocumentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    title: str
    content: str
    category: str
    source_type: str
    source_ref: str | None = None
    is_active: bool
    updated_at: datetime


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
    candidates: int
    learned_docs: int
    skipped_dynamic: int
    skipped_empty: int
    redactions_applied: int


def _to_doc_response(doc: KnowledgeDocument) -> KnowledgeDocumentResponse:
    return KnowledgeDocumentResponse(
        id=doc.id,
        tenant_id=doc.tenant_id,
        title=doc.title,
        content=doc.content,
        category=doc.category,
        source_type=doc.source_type,
        source_ref=doc.source_ref,
        is_active=doc.is_active,
        updated_at=doc.updated_at,
    )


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
    return _to_doc_response(doc)


@router.get(
    "/knowledge/documents",
    response_model=list[KnowledgeDocumentResponse],
    dependencies=[Depends(require_internal_auth)],
)
async def list_knowledge_documents(
    category: str | None = Query(default=None, max_length=64),
    include_inactive: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=300),
    tenant_id: str = Depends(get_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> list[KnowledgeDocumentResponse]:
    stmt = select(KnowledgeDocument).where(KnowledgeDocument.tenant_id == tenant_id)
    if category:
        stmt = stmt.where(KnowledgeDocument.category == category)
    if not include_inactive:
        stmt = stmt.where(KnowledgeDocument.is_active.is_(True))
    stmt = stmt.order_by(KnowledgeDocument.updated_at.desc()).limit(limit)
    docs = (await session.scalars(stmt)).all()
    return [_to_doc_response(d) for d in docs]


@router.patch(
    "/knowledge/documents/{doc_id}",
    response_model=KnowledgeDocumentResponse,
    dependencies=[Depends(require_internal_auth)],
)
async def review_update_knowledge_document(
    doc_id: str,
    req: KnowledgeUpdateRequest,
    tenant_id: str = Depends(get_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> KnowledgeDocumentResponse:
    doc = await session.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.tenant_id == tenant_id,
            KnowledgeDocument.id == doc_id,
        )
    )
    if doc is None or doc.source_type != "manual":
        raise NotFoundError(f"Editable manual document '{doc_id}' not found.")

    text_changed = False
    if req.title is not None:
        doc.title = redact_pii(req.title).redacted_text.strip()
        text_changed = True
    if req.content is not None:
        doc.content = redact_pii(req.content).redacted_text.strip()
        text_changed = True
    if req.category is not None:
        doc.category = req.category.strip()
        text_changed = True
    if req.is_active is not None:
        doc.is_active = req.is_active

    if text_changed:
        doc.content_hash = hashlib.sha256(
            f"{doc.category}:{doc.title}\n{doc.content}".encode()
        ).hexdigest()
        await KnowledgeRAGStore(session).index(doc)

    await session.commit()
    await session.refresh(doc)
    return _to_doc_response(doc)


@router.delete(
    "/knowledge/documents/{doc_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_internal_auth)],
)
async def delete_knowledge_document(
    doc_id: str,
    tenant_id: str = Depends(get_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    doc = await session.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.tenant_id == tenant_id,
            KnowledgeDocument.id == doc_id,
        )
    )
    if doc is None or doc.source_type != "manual":
        raise NotFoundError(f"Editable manual document '{doc_id}' not found.")
    await session.delete(doc)
    await session.commit()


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
    try:
        report = await pipeline.run_batch(tenant_id, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(503, "Learning paused; retry later") from exc
    return LearningRunResponse(
        tenant_id=report.tenant_id,
        scanned_turns=report.scanned_turns,
        candidates=report.candidates,
        learned_docs=report.learned_docs,
        skipped_dynamic=report.skipped_dynamic,
        skipped_empty=report.skipped_empty,
        redactions_applied=report.redactions_applied,
    )


@router.post("/knowledge/reindex", dependencies=[Depends(require_internal_auth)])
async def rebuild_index(
    tenant_id: str = Depends(get_tenant_id), session: AsyncSession = Depends(get_db_session)
) -> dict:
    return {"indexed": await KnowledgeRAGStore(session).reindex(tenant_id)}

"""Review and publishing boundary. Excel carries decisions, never credentials."""

import hashlib
from io import BytesIO
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from openpyxl import Workbook, load_workbook
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.db.models import Candidate, KnowledgeDocument, KnowledgeVersion
from erp_agent.db.session import get_db_session
from erp_agent.learning.ktr_evidence import assess_all
from erp_agent.learning.pii_redactor import redact_pii
from erp_agent.learning.pipeline import reusable
from erp_agent.learning.rag_store import KnowledgeRAGStore

router = APIRouter(prefix="/reviews", dependencies=[Depends(require_internal_auth)])


class Decision(BaseModel):
    action: Literal["approve", "reject", "edit"]
    question: str | None = Field(None, max_length=255)
    answer: str | None = Field(None, max_length=5000)
    reviewer: str = Field("operator", min_length=1, max_length=80)
    note: str = ""
    revision: str | None = None


async def pending(tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)):
    return (
        await db.scalars(
            select(Candidate)
            .where(Candidate.tenant_id == tenant, Candidate.status == "pending")
            .order_by(Candidate.created_at)
            .limit(500)
        )
    ).all()


async def publish(db, tenant, item, doc, candidate, reviewer, note):
    previous = await db.scalar(
        select(KnowledgeVersion)
        .where(KnowledgeVersion.tenant_id == tenant, KnowledgeVersion.item == item)
        .order_by(KnowledgeVersion.version.desc())
        .limit(1)
    )
    if previous:
        old = await db.get(KnowledgeDocument, previous.document_id)
        old.is_active = False
    doc.is_active = True
    version = KnowledgeVersion(
        tenant_id=tenant,
        item=item,
        version=previous.version + 1 if previous else 1,
        document_id=doc.id,
        candidate_id=candidate,
        reviewer=reviewer,
        note=note,
    )
    db.add(version)
    await db.flush()
    return version


async def decide(db, tenant, key, d):
    from erp_agent.learning.fault_cases import LOCK, TAG

    existing = await db.get(Candidate, key, populate_existing=True)
    case = bool(existing and existing.tenant_id == tenant and TAG in existing.sources)
    if d.revision and (not existing or d.revision != existing.updated_at.isoformat()):
        raise HTTPException(409, "Case changed; refresh before reviewing")
    row = await db.scalar(
        update(Candidate)
        .where(Candidate.id == key, Candidate.tenant_id == tenant, Candidate.status == "pending")
        .where(Candidate.updated_at == existing.updated_at if case or d.revision else True)
        .values(note=existing.note if case else redact_pii(d.note).redacted_text)
        .returning(Candidate)
    )
    if not row:
        raise HTTPException(409, "Candidate missing or already reviewed")
    if d.action == "reject":
        row.status = "rejected"
        return {"status": row.status}
    q = redact_pii(d.question or row.question).redacted_text.strip()
    a = redact_pii(d.answer or row.answer).redacted_text.strip()
    if len(q) > 255 or not reusable(q, a):
        raise HTTPException(422, "Not reusable static knowledge")
    row.question, row.answer = q, a
    if d.action == "edit":
        if case and LOCK not in row.sources:
            row.sources = [*row.sources, LOCK]
        return {"status": "pending"}
    item = hashlib.sha256(q.casefold().strip("？? ").encode()).hexdigest()
    doc = await KnowledgeRAGStore(db).upsert_document(
        tenant,
        title=q,
        content=a,
        category="reviewed",
        source_type="approved",
        source_ref=key,
        auto_commit=False,
    )
    if doc.source_type != "approved":
        raise HTTPException(409, "Duplicate manual document")
    version = await publish(db, tenant, item, doc, key, d.reviewer, row.note)
    row.status = "approved"
    return {"status": row.status, "version": version.version, "id": version.id}


@router.get("/versions")
async def versions(
    tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)
):
    return (
        await db.scalars(
            select(KnowledgeVersion)
            .where(KnowledgeVersion.tenant_id == tenant)
            .order_by(KnowledgeVersion.created_at.desc())
            .limit(500)
        )
    ).all()


@router.post("/versions/{key}/restore")
async def restore(
    key: str, tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)
):
    v = await db.get(KnowledgeVersion, key)
    if not v or v.tenant_id != tenant:
        raise HTTPException(404)
    doc = await db.get(KnowledgeDocument, v.document_id)
    await KnowledgeRAGStore(db).index(doc)
    restored = await publish(db, tenant, v.item, doc, v.candidate_id, "operator", "restore " + key)
    await db.commit()
    return {"version": restored.version}


@router.get("/excel")
async def export(tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)):
    wb = Workbook()
    sheet = wb.active
    sheet.append(["id", "question", "answer", "action", "note", "confidence"])
    for row in await pending(tenant, db):
        sheet.append([row.id, row.question, row.answer, "", "", row.confidence])
        for cell in sheet[sheet.max_row][:5]:
            cell.data_type = "s"
    buf = BytesIO()
    wb.save(buf)
    return Response(
        buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=review.xlsx"},
    )


@router.post("/excel")
async def upload(
    file: UploadFile,
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
):
    data = await file.read(3000001)
    if len(data) > 3000000:
        raise HTTPException(413)
    try:
        book = load_workbook(BytesIO(data), read_only=True, data_only=True)
        rows = list(book.active.iter_rows(min_row=2, max_row=501, max_col=5, values_only=True))
        book.close()
        changes = [
            (key, Decision(question=q, answer=a, action=action, note=note or ""))
            for key, q, a, action, note in rows
            if action
        ]
    except Exception as exc:
        raise HTTPException(422, "Invalid review workbook") from exc
    for key, decision in changes:
        await decide(db, tenant, key, decision)
    await db.commit()
    return {"reviewed": len(changes)}


@router.get("")
async def queue(tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)):
    rows = await pending(tenant, db)
    evidence = assess_all(rows)
    return [dict(jsonable_encoder(row), audit=evidence[row.id]) for row in rows]


class Batch(BaseModel):
    revisions: dict[str, str] = Field(min_length=1, max_length=150)
    group: Literal["KTPocket 官网", "Android 通用"]


@router.post("/batch")
async def batch(
    body: Batch, tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)
):
    rows = list(
        await db.scalars(
            select(Candidate)
            .where(Candidate.tenant_id == tenant, Candidate.status.in_(("pending", "approved")))
            .execution_options(populate_existing=True)
        )
    )
    evidence = assess_all(rows)
    allowed = {
        r.id: r for r in rows if r.status == "pending" and evidence[r.id]["group"] == body.group
    }
    for key, rev in body.revisions.items():
        if key not in allowed or allowed[key].updated_at.isoformat() != rev:
            raise HTTPException(409, "Review changed or outside evidence group")
    try:
        for key, rev in body.revisions.items():
            await decide(
                db, tenant, key, Decision(action="approve", revision=rev, note=allowed[key].note)
            )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {"reviewed": len(body.revisions)}


@router.post("/{key}")
async def review(
    key: str,
    d: Decision,
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
):
    result = await decide(db, tenant, key, d)
    await db.commit()
    return result

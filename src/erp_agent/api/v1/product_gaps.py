"""Authenticated trial worklist. Submitting an answer only creates a review candidate."""

import hashlib
import re
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.db.models import Candidate, GapContext, GapEdit, ProductCheck
from erp_agent.db.session import get_db_session
from erp_agent.learning.demand_board import board
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.pipeline import reusable
from erp_agent.learning.product_focus import eligible_pair, relevant
from erp_agent.learning.thread_review import clean

router = APIRouter(prefix="/product-gaps", dependencies=[Depends(require_internal_auth)])
MANUAL = "人工补充"


class Supplement(BaseModel):
    question: str = Field(min_length=1, max_length=255)
    answer: str = Field(min_length=1, max_length=600)
    revision: int = Field(0, ge=0)


class Edit(BaseModel):
    question: str = Field(min_length=1, max_length=255)
    model: str = Field("", max_length=50)
    answer: str = Field("", max_length=600)
    revision: int = Field(0, ge=0)


def normalize(text):
    return re.sub(r"[\W_]+", "", text.casefold())


async def gaps(db, tenant):
    if tenant != TENANT:
        raise HTTPException(404)
    groups = defaultdict(list)
    for row in await db.scalars(
        select(ProductCheck)
        .where(ProductCheck.tenant_id == TENANT, ProductCheck.question != "")
        .order_by(ProductCheck.sent_at.desc(), ProductCheck.id)
    ):
        if relevant(row.question):
            groups[normalize(row.question)].append(row)
    links = defaultdict(list)
    for c in await db.scalars(select(Candidate).where(Candidate.tenant_id == TENANT)):
        for source in c.sources:
            links[source].append(c)
    previews = {
        x.id: x for x in await db.scalars(select(GapContext).where(GapContext.tenant_id == TENANT))
    }
    edits = {x.id: x for x in await db.scalars(select(GapEdit).where(GapEdit.tenant_id == TENANT))}
    result = []
    for rows in groups.values():
        # A later occurrence must not detach a saved edit or an existing preview.
        row = min(rows, key=lambda x: (x.id not in edits, x.id not in previews, x.created_at, x.id))
        edit = edits.get(row.id)
        related = {c.id: c for r in rows for c in links[r.id]}
        if any(
            c.status == "approved" or (c.status == "pending" and MANUAL in c.sources)
            for c in related.values()
        ):
            continue
        draft = previews.get(row.id)
        cases = [c for c in links[row.id] if c.status == "pending" and "故障案例" in c.sources]
        model = None
        if not edit and len(cases) == 1 and len(rows) == 1 and row.origin == "私聊":
            found = re.match(r"^(KTR\d{0,3}|KTPocket) 出现", cases[0].question)
            if found and row.product == "机型待确认" and not (draft and draft.model_name):
                model = found[1]
        result.append(
            dict(
                revision=edit.revision if edit else 0,
                context=dict(
                    model=edit.model_name,
                    answer=edit.answer,
                    note="已保存人工修改，后台不会改写。",
                    evidence=[],
                )
                if edit
                else dict(
                    model=model,
                    answer=draft.answer if draft else "",
                    note=cases[0].note,
                    evidence=[],
                )
                if model
                else dict(
                    model=draft.model_name,
                    answer=draft.answer,
                    note=draft.note,
                    evidence=[x["text"] for x in draft.evidence],
                )
                if draft
                else None,
                id=row.id,
                question=edit.question if edit else row.question,
                product=model or row.product,
                origin=row.origin,
                count=len(rows),
                weak=any(c.status == "pending" for c in related.values()),
            )
        )
    return sorted(result, key=lambda x: (x["product"] == "机型待确认", -x["count"]))


@router.get("")
async def listing(tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)):
    return await gaps(db, tenant)


@router.get("/demands")
async def demands(tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)):
    return await board(db, tenant, await gaps(db, tenant))


async def editable(db, tenant, key):
    items = await gaps(db, tenant)
    item = next((x for x in items if x["id"] == key), None)
    if item:
        return item
    return next(
        (x for x in await board(db, tenant, items) if x["id"] == key and x["status"] == "待补充"),
        None,
    )


@router.post("/{key}/edit")
async def save_edit(
    key: str,
    body: Edit,
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
):
    item = await editable(db, tenant, key)
    if not item or item["revision"] != body.revision:
        raise HTTPException(409, "Refresh list")
    values = dict(
        question=clean(body.question), model_name=clean(body.model), answer=clean(body.answer)
    )
    if (
        not values["question"]
        or (body.answer.strip() and not values["answer"])
        or (body.model.strip() and not values["model_name"])
    ):
        raise HTTPException(422, "Invalid draft")
    if body.revision:
        changed = await db.execute(
            update(GapEdit)
            .where(
                GapEdit.id == key, GapEdit.tenant_id == tenant, GapEdit.revision == body.revision
            )
            .values(**values, revision=body.revision + 1)
        )
        if changed.rowcount != 1:
            raise HTTPException(409, "Draft changed")
    else:
        db.add(GapEdit(id=key, tenant_id=tenant, **values))
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Draft changed") from exc
    return {"revision": body.revision + 1}


@router.post("/{key}")
async def submit(
    key: str,
    body: Supplement,
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
):
    item = await editable(db, tenant, key)
    if not item or item["revision"] != body.revision:
        raise HTTPException(409, "Refresh list")
    q, a = clean(body.question), clean(body.answer)
    if (
        not q
        or not a
        or len(q) > 255
        or (not relevant(q) and "category" not in item)
        or not eligible_pair(q, a)
        or not reusable(q, a)
    ):
        raise HTTPException(422, "Static product knowledge only")
    previous = await db.scalars(
        select(Candidate).where(Candidate.tenant_id == TENANT, Candidate.status == "rejected")
    )
    attempt = sum(key in c.sources and MANUAL in c.sources for c in previous)
    cid = hashlib.sha256(f"{TENANT}:supplement:{key}:{attempt}".encode()).hexdigest()
    db.add(
        Candidate(
            id=cid,
            tenant_id=TENANT,
            question=q,
            answer=a,
            confidence=0.95,
            sources=[key, MANUAL, item["origin"], item["product"]],
            status="pending",
        )
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Already submitted") from exc
    return {"id": cid, "status": "pending"}

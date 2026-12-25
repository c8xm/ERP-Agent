"""Authenticated trial worklist. Submitting an answer only creates a review candidate."""

import hashlib
import re
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.db.models import Candidate, GapContext, ProductCheck
from erp_agent.db.session import get_db_session
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.pipeline import reusable
from erp_agent.learning.product_focus import eligible_pair, relevant
from erp_agent.learning.thread_review import clean

router = APIRouter(prefix="/product-gaps", dependencies=[Depends(require_internal_auth)])
MANUAL = "人工补充"


class Supplement(BaseModel):
    question: str = Field(min_length=1, max_length=255)
    answer: str = Field(min_length=1, max_length=600)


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
    result = []
    for rows in groups.values():
        row = rows[0]
        related = {c.id: c for r in rows for c in links[r.id]}
        if any(
            c.status == "approved" or (c.status == "pending" and MANUAL in c.sources)
            for c in related.values()
        ):
            continue
        draft = previews.get(row.id)
        result.append(
            dict(
                context=dict(
                    model=draft.model_name,
                    answer=draft.answer,
                    note=draft.note,
                    evidence=[x["text"] for x in draft.evidence],
                )
                if draft
                else None,
                id=row.id,
                question=row.question,
                product=row.product,
                origin=row.origin,
                count=len(rows),
                weak=any(c.status == "pending" for c in related.values()),
            )
        )
    return sorted(result, key=lambda x: (x["product"] == "机型待确认", -x["count"]))


@router.get("")
async def listing(tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)):
    return await gaps(db, tenant)


@router.post("/{key}")
async def submit(
    key: str,
    body: Supplement,
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
):
    item = next((x for x in await gaps(db, tenant) if x["id"] == key), None)
    if not item:
        raise HTTPException(409, "Refresh list")
    q, a = clean(body.question), clean(body.answer)
    if (
        not q
        or not a
        or len(q) > 255
        or not relevant(q)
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

"""Read-only FAQ replay. No message adapter, model or learning job is involved."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.channels.approved_reply import plan, published
from erp_agent.db.session import get_db_session
from erp_agent.learning.group_triage import TENANT

router = APIRouter(prefix="/reply-preview", dependencies=[Depends(require_internal_auth)])


class Scenario(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    group: bool = False
    mentioned: bool = False


@router.get("")
async def summary(tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)):
    if tenant != TENANT:
        raise HTTPException(404)
    docs = list((await db.scalars(published(tenant))).unique())
    return {"approved": len(docs), "examples": [d.title for d in docs[:5]]}


@router.post("")
async def preview(
    body: Scenario, tenant: str = Depends(get_tenant_id), db: AsyncSession = Depends(get_db_session)
):
    if tenant != TENANT:
        raise HTTPException(404)
    return asdict(await plan(db, tenant, body.question, group=body.group, mentioned=body.mentioned))

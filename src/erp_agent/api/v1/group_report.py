"""Authenticated, local read-only reports by China calendar day."""

from datetime import UTC, date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.db.models import Candidate, RawMessage
from erp_agent.db.models import GroupInsight as G
from erp_agent.db.session import get_db_session
from erp_agent.learning.group_study import TRUST
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.trial_privacy import scrub

router = APIRouter(dependencies=[Depends(require_internal_auth)])
CHINA = timezone(timedelta(hours=8))


@router.get("/group-report")
async def report(
    day: date | None = None,
    tenant: str = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_db_session),
):
    if tenant != TENANT:
        raise HTTPException(404)
    day = day or datetime.now(CHINA).date()
    start = datetime.combine(day, datetime.min.time(), tzinfo=CHINA).astimezone(UTC)
    period = (G.tenant_id == TENANT, G.sent_at >= start, G.sent_at < start + timedelta(days=1))
    counts = dict(
        (await db.execute(select(G.kind, func.count()).where(*period).group_by(G.kind))).all()
    )
    by_status = dict(
        (
            await db.execute(
                select(Candidate.status, func.count(func.distinct(Candidate.id)))
                .join(G, G.candidate_id == Candidate.id)
                .where(*period, Candidate.tenant_id == TENANT)
                .group_by(Candidate.status)
            )
        ).all()
    )
    reply = aliased(G)
    active = exists(
        select(reply.id)
        .join(Candidate, reply.candidate_id == Candidate.id)
        .where(
            reply.tenant_id == TENANT,
            Candidate.tenant_id == TENANT,
            reply.question_id == G.id,
            Candidate.status.in_(["pending", "approved"]),
        )
    )
    unresolved = (G.tenant_id == TENANT, G.kind == "Q", ~active)
    pool = await db.scalar(select(func.count()).select_from(G).where(*unresolved))

    def view(row):
        return dict(
            question=scrub(row.summary),
            product=row.product,
            category=row.category,
            time=row.sent_at.replace(tzinfo=UTC).astimezone(CHINA).strftime("%m-%d %H:%M"),
        )

    open_items = [
        view(row)
        for row in (
            await db.scalars(select(G).where(*unresolved).order_by(G.sent_at.desc()).limit(50))
        ).all()
    ]
    recent = (
        await db.scalars(
            select(G).where(*period, G.kind == "Q").order_by(G.sent_at.desc()).limit(50)
        )
    ).all()
    answers = {}
    if recent:
        links = await db.execute(
            select(
                G.question_id, G.source, Candidate.status, Candidate.answer, Candidate.confidence
            )
            .join(Candidate, G.candidate_id == Candidate.id)
            .where(
                G.tenant_id == TENANT,
                Candidate.tenant_id == TENANT,
                G.question_id.in_([q.id for q in recent]),
            )
            .order_by(G.sent_at)
        )
        for key, source, status, answer, score in links.unique():
            if status != "rejected":
                answers.setdefault(key, []).append(
                    dict(source=source, status=status, answer=scrub(answer)[:500], score=score)
                )
    waiting = await db.scalar(
        select(func.count())
        .select_from(RawMessage)
        .where(
            RawMessage.tenant_id == TENANT,
            RawMessage.role.in_(list(TRUST)),
            ~exists().where(G.id == RawMessage.id),
        )
    )
    return dict(
        day=day.isoformat(),
        counts=counts,
        total=sum(counts.values()),
        reviews=by_status,
        waiting=waiting,
        open_count=pool,
        open_items=open_items,
        threads=[{**view(row), "answers": answers.get(row.id, [])} for row in recent],
    )

"""Rank customer needs independently of publication. Keep the existing draft as editor."""

import re
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import select

from erp_agent.db.models import Candidate, DemandCheck, GapEdit, ProductCheck
from erp_agent.learning.demand_topics import intent, normalized
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.product_focus import BRAND, TOPIC


def relevance(title, product):
    if BRAND.search(product) or BRAND.search(title):
        return 3
    if re.search(r"(?i)\bnova\b|nova内存|中雕|air mini|rp\d+|香蕉掌机", title):
        return 1
    if TOPIC.search(title) or re.search(r"模拟器|滤镜|游戏|TF卡|卡槽|软件|以旧换新|掌机", title):
        return 2
    return 1


async def board(db, tenant, worklist):
    if tenant != TENANT:
        raise HTTPException(404)
    rows = list(
        await db.scalars(
            select(DemandCheck)
            .where(
                DemandCheck.tenant_id == tenant, DemandCheck.title != "", DemandCheck.topic != ""
            )
            .order_by(DemandCheck.created_at, DemandCheck.id)
        )
    )
    by_key = {r["id"]: r for r in worklist}
    aliases = defaultdict(list)
    for check in await db.scalars(
        select(ProductCheck).where(ProductCheck.tenant_id == tenant, ProductCheck.question != "")
    ):
        aliases[(normalized(check.question), check.product)].append(check.id)
    edits = {r.id: r for r in await db.scalars(select(GapEdit).where(GapEdit.tenant_id == tenant))}
    links = defaultdict(list)
    for c in await db.scalars(select(Candidate).where(Candidate.tenant_id == tenant)):
        for k in c.sources:
            links[k].append(c)
    groups = defaultdict(list)
    # A later, completed fragment sequence supersedes a partial extraction.
    superseded = {key for row in rows for key in row.fragments if key != row.id}
    for r in rows:
        if r.category == "购买需求" and re.search(
            r"不(?:会|打算|准备|想|考虑)?再?(?:购买|买入|买)|曾有购买|放弃购买", r.title
        ):
            continue
        if r.id not in superseded and not re.search(
            "(?i)修改器|金手指|破解|烧录卡|红包|优惠券|加群|隐藏|"
            "安伯尼克|RG ?Vita|KPA(?![a-z])|477m|奥丁|任天堂",
            r.title,
        ):
            groups[r.topic].append(r)
    result = []
    for group in groups.values():
        root = group[0]
        ids = list(dict.fromkeys(k for r in group for k in r.fragments))
        for r in group:
            ids.extend(aliases[(normalized(r.title), r.product)])
        related = [c for k in ids for c in links[k]]
        status = "待补充"
        if any(c.status == "approved" for c in related):
            status = "已审核"
        elif any(c.status == "pending" and "人工补充" in c.sources for c in related):
            status = "待审核"
        owner = next((k for k in ids if k in edits), root.id)
        base = by_key.get(owner) or next((by_key[k] for k in ids if k in by_key), None)
        if owner in edits and owner not in by_key:
            base = None
        if base:
            item = dict(base)
        else:
            edit = edits.get(owner)
            item = dict(
                id=owner,
                question=edit.question if edit else root.title,
                product=root.product,
                context=dict(
                    model=edit.model_name,
                    answer=edit.answer,
                    note="已保存人工修改，后台不会改写。",
                    evidence=[],
                )
                if edit
                else None,
                revision=edit.revision if edit else 0,
                weak=any(c.status == "pending" for c in related),
            )
        rank = relevance(root.title, root.product)
        result.append(
            dict(
                **{
                    **item,
                    "count": len(group),
                    "origin": " / ".join(sorted({r.origin for r in group})),
                },
                category=intent(root.title, root.category),
                title=root.title,
                variants=list(dict.fromkeys(r.title for r in group)),
                level=rank,
                fragments=sum(len(r.fragments) for r in group),
                status=status,
                last=max(r.sent_at for r in group).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        )
    return sorted(
        result, key=lambda x: (x["level"] * x["count"], x["level"], x["last"]), reverse=True
    )

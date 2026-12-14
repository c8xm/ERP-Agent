"""Operations dashboard overview KPIs endpoint for Next.js Ops Console."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.db.models import (
    ConversationTurn,
    Customer,
    InventoryBalance,
    KnowledgeDocument,
    OpsApprovalRequest,
    Order,
    ProductSKU,
    Warehouse,
)
from erp_agent.db.session import get_db_session
from erp_agent.ports.erp import ERPProviderInfo
from erp_agent.ports.registry import channel_registry, erp_registry

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class DashboardOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    warehouses_count: int
    active_skus_count: int
    customers_count: int
    total_on_hand_qty: int
    total_reserved_qty: int
    total_available_qty: int
    pending_approvals_count: int
    orders_by_status: dict[str, int]
    unlearned_turns_count: int
    active_knowledge_docs_count: int
    erp_providers: list[ERPProviderInfo]
    channel_adapters: list[str]


@router.get(
    "/overview",
    response_model=DashboardOverviewResponse,
    dependencies=[Depends(require_internal_auth)],
)
async def get_dashboard_overview(
    tenant_id: str = Depends(get_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> DashboardOverviewResponse:
    warehouses_count = int(
        await session.scalar(
            select(func.count(Warehouse.id)).where(Warehouse.tenant_id == tenant_id)
        )
        or 0
    )
    active_skus_count = int(
        await session.scalar(
            select(func.count(ProductSKU.id)).where(
                ProductSKU.tenant_id == tenant_id,
                ProductSKU.is_active.is_(True),
            )
        )
        or 0
    )
    customers_count = int(
        await session.scalar(select(func.count(Customer.id)).where(Customer.tenant_id == tenant_id))
        or 0
    )

    inv_row = (
        await session.execute(
            select(
                func.coalesce(func.sum(InventoryBalance.on_hand_qty), 0),
                func.coalesce(func.sum(InventoryBalance.reserved_qty), 0),
            ).where(InventoryBalance.tenant_id == tenant_id)
        )
    ).one()
    on_hand = int(inv_row[0])
    reserved = int(inv_row[1])

    pending_approvals = int(
        await session.scalar(
            select(func.count(OpsApprovalRequest.id)).where(
                OpsApprovalRequest.tenant_id == tenant_id,
                OpsApprovalRequest.status == "pending",
            )
        )
        or 0
    )

    order_rows = (
        await session.execute(
            select(Order.status, func.count(Order.id))
            .where(Order.tenant_id == tenant_id)
            .group_by(Order.status)
        )
    ).all()
    orders_by_status = {str(status): int(cnt) for status, cnt in order_rows}

    unlearned_turns = int(
        await session.scalar(
            select(func.count(ConversationTurn.id)).where(
                ConversationTurn.tenant_id == tenant_id,
                ConversationTurn.learned_at.is_(None),
            )
        )
        or 0
    )
    active_docs = int(
        await session.scalar(
            select(func.count(KnowledgeDocument.id)).where(
                KnowledgeDocument.tenant_id == tenant_id,
                KnowledgeDocument.is_active.is_(True),
            )
        )
        or 0
    )

    return DashboardOverviewResponse(
        tenant_id=tenant_id,
        warehouses_count=warehouses_count,
        active_skus_count=active_skus_count,
        customers_count=customers_count,
        total_on_hand_qty=on_hand,
        total_reserved_qty=reserved,
        total_available_qty=on_hand - reserved,
        pending_approvals_count=pending_approvals,
        orders_by_status=orders_by_status,
        unlearned_turns_count=unlearned_turns,
        active_knowledge_docs_count=active_docs,
        erp_providers=erp_registry.list_providers(),
        channel_adapters=channel_registry.list_adapters(),
    )

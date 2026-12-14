"""Order FSM and split-package shipment endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field

from erp_agent.api.deps import get_erp_connector, get_tenant_id, require_internal_auth
from erp_agent.ports.erp import (
    BaseERPConnector,
    OrderCreateRequest,
    OrderDetailView,
    OrderStatus,
    ShipmentCreateRequest,
    ShipmentDetailView,
)

router = APIRouter(prefix="/orders", tags=["orders"])


class OrderTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: OrderStatus
    reason: str | None = Field(default=None, max_length=500)


@router.post("", response_model=OrderDetailView, status_code=status.HTTP_201_CREATED)
async def create_order(
    req: OrderCreateRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> OrderDetailView:
    return await erp.create_order(tenant_id, req)


@router.get("", response_model=list[OrderDetailView])
async def list_orders(
    customer_id: str | None = Query(default=None, max_length=36),
    order_status: OrderStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> list[OrderDetailView]:
    return await erp.list_orders(
        tenant_id, customer_id=customer_id, status=order_status, limit=limit
    )


@router.get("/{order_id}", response_model=OrderDetailView)
async def get_order(
    order_id: str,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> OrderDetailView:
    return await erp.get_order(tenant_id, order_id)


@router.post("/{order_id}/transition", response_model=OrderDetailView)
async def transition_order(
    order_id: str,
    req: OrderTransitionRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> OrderDetailView:
    return await erp.transition_order_status(
        tenant_id, order_id, req.target_status, reason=req.reason
    )


@router.post(
    "/{order_id}/shipments",
    response_model=ShipmentDetailView,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_internal_auth)],
)
async def create_shipment(
    order_id: str,
    req: ShipmentCreateRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> ShipmentDetailView:
    return await erp.create_shipment(tenant_id, order_id, req)

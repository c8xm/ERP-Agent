"""Warehouse and SKU endpoints with strict public/internal cost isolation."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status

from erp_agent.api.deps import get_erp_connector, get_tenant_id, require_internal_auth
from erp_agent.ports.erp import (
    BaseERPConnector,
    InternalSKUView,
    PublicSKUView,
    SKUCreateRequest,
    WarehouseCreateRequest,
    WarehouseView,
)

router = APIRouter(tags=["skus-and-warehouses"])


@router.post(
    "/warehouses",
    response_model=WarehouseView,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_internal_auth)],
)
async def create_warehouse(
    req: WarehouseCreateRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> WarehouseView:
    return await erp.create_warehouse(tenant_id, req)


@router.get("/warehouses", response_model=list[WarehouseView])
async def list_warehouses(
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> list[WarehouseView]:
    return await erp.list_warehouses(tenant_id)


@router.post(
    "/skus",
    response_model=InternalSKUView,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_internal_auth)],
)
async def create_sku(
    req: SKUCreateRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> InternalSKUView:
    return await erp.create_sku(tenant_id, req)


@router.get("/skus/public", response_model=list[PublicSKUView])
async def list_public_skus(
    search: str | None = Query(default=None, max_length=128),
    active_only: bool = Query(default=True),
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> list[PublicSKUView]:
    return await erp.list_public_skus(tenant_id, search=search, active_only=active_only)


@router.get("/skus/public/{sku_id}", response_model=PublicSKUView)
async def get_public_sku(
    sku_id: str,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> PublicSKUView:
    return await erp.get_public_sku(tenant_id, sku_id)


@router.get(
    "/skus/internal/{sku_id}",
    response_model=InternalSKUView,
    dependencies=[Depends(require_internal_auth)],
)
async def get_internal_sku(
    sku_id: str,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> InternalSKUView:
    return await erp.get_internal_sku(tenant_id, sku_id)

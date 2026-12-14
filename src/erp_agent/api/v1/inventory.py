"""Immutable double-entry inventory endpoints and reconciliation API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from erp_agent.api.deps import get_erp_connector, get_tenant_id, require_internal_auth
from erp_agent.ports.erp import (
    BaseERPConnector,
    InventoryLedgerEntryView,
    InventoryMovementRequest,
    ReconciliationReport,
    StockSnapshotView,
)

router = APIRouter(prefix="/inventory", tags=["inventory"])


@router.post(
    "/inbound",
    response_model=StockSnapshotView,
    dependencies=[Depends(require_internal_auth)],
)
async def inbound_stock(
    req: InventoryMovementRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> StockSnapshotView:
    return await erp.inbound_stock(tenant_id, req)


@router.post("/reserve", response_model=StockSnapshotView)
async def reserve_stock(
    req: InventoryMovementRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> StockSnapshotView:
    return await erp.reserve_stock(tenant_id, req)


@router.post("/release", response_model=StockSnapshotView)
async def release_stock(
    req: InventoryMovementRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> StockSnapshotView:
    return await erp.release_stock(tenant_id, req)


@router.post(
    "/commit",
    response_model=StockSnapshotView,
    dependencies=[Depends(require_internal_auth)],
)
async def commit_stock(
    req: InventoryMovementRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> StockSnapshotView:
    return await erp.commit_stock(tenant_id, req)


@router.get("/snapshot", response_model=StockSnapshotView)
async def get_stock_snapshot(
    warehouse_id: str = Query(min_length=1, max_length=36),
    sku_id: str = Query(min_length=1, max_length=36),
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> StockSnapshotView:
    return await erp.get_stock_snapshot(tenant_id, warehouse_id=warehouse_id, sku_id=sku_id)


@router.get("/ledger", response_model=list[InventoryLedgerEntryView])
async def list_inventory_ledger(
    warehouse_id: str | None = Query(default=None, max_length=36),
    sku_id: str | None = Query(default=None, max_length=36),
    limit: int = Query(default=100, ge=1, le=500),
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> list[InventoryLedgerEntryView]:
    return await erp.list_inventory_ledger(
        tenant_id, warehouse_id=warehouse_id, sku_id=sku_id, limit=limit
    )


@router.get(
    "/reconcile",
    response_model=ReconciliationReport,
    dependencies=[Depends(require_internal_auth)],
)
async def reconcile_inventory(
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> ReconciliationReport:
    return await erp.reconcile_inventory(tenant_id)

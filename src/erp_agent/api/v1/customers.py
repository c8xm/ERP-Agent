"""Customer identity graph and agreement/tier price quote endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status

from erp_agent.api.deps import get_erp_connector, get_tenant_id, require_internal_auth
from erp_agent.ports.erp import (
    BaseERPConnector,
    CustomerCreateRequest,
    CustomerIdentityBindRequest,
    CustomerIdentityView,
    CustomerProfileView,
    PriceAgreementCreateRequest,
    PriceAgreementView,
    ResolvedPriceView,
)

router = APIRouter(prefix="/customers", tags=["customers"])


@router.post("", response_model=CustomerProfileView, status_code=status.HTTP_201_CREATED)
async def create_customer(
    req: CustomerCreateRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> CustomerProfileView:
    return await erp.create_customer(tenant_id, req)


@router.get("/resolve-identity", response_model=CustomerProfileView)
async def resolve_customer_identity(
    platform: str = Query(min_length=1, max_length=32),
    external_user_id: str = Query(min_length=1, max_length=128),
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> CustomerProfileView:
    return await erp.resolve_customer_by_identity(
        tenant_id, platform=platform, external_user_id=external_user_id
    )


@router.get("/{customer_id}", response_model=CustomerProfileView)
async def get_customer(
    customer_id: str,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> CustomerProfileView:
    return await erp.get_customer(tenant_id, customer_id)


@router.post(
    "/{customer_id}/identities",
    response_model=CustomerIdentityView,
    status_code=status.HTTP_201_CREATED,
)
async def bind_customer_identity(
    customer_id: str,
    req: CustomerIdentityBindRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> CustomerIdentityView:
    return await erp.bind_customer_identity(tenant_id, customer_id, req)


@router.post(
    "/{customer_id}/agreements",
    response_model=PriceAgreementView,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_internal_auth)],
)
async def create_price_agreement(
    customer_id: str,
    req: PriceAgreementCreateRequest,
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> PriceAgreementView:
    return await erp.create_price_agreement(tenant_id, customer_id, req)


@router.get("/{customer_id}/quote", response_model=ResolvedPriceView)
async def quote_customer_price(
    customer_id: str,
    sku_id: str = Query(min_length=1, max_length=36),
    quantity: int = Query(default=1, ge=1),
    tenant_id: str = Depends(get_tenant_id),
    erp: BaseERPConnector = Depends(get_erp_connector),
) -> ResolvedPriceView:
    return await erp.resolve_customer_price(
        tenant_id, customer_id=customer_id, sku_id=sku_id, quantity=quantity
    )

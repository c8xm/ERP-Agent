"""SKU & Warehouse service with structural cost_price isolation."""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.core.exceptions import ConflictError, NotFoundError
from erp_agent.db.models import ProductSKU, Warehouse
from erp_agent.ports.erp import (
    InternalSKUView,
    PublicSKUView,
    SKUCreateRequest,
    WarehouseCreateRequest,
    WarehouseView,
)

# Explicit column projection that physically omits `ProductSKU.cost_price`.
_PUBLIC_SKU_COLUMNS = (
    ProductSKU.id,
    ProductSKU.tenant_id,
    ProductSKU.sku_code,
    ProductSKU.name,
    ProductSKU.category,
    ProductSKU.spec,
    ProductSKU.unit,
    ProductSKU.list_price,
    ProductSKU.currency,
    ProductSKU.attributes,
    ProductSKU.is_active,
    ProductSKU.created_at,
    ProductSKU.updated_at,
)


class SKUService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_warehouse(self, tenant_id: str, req: WarehouseCreateRequest) -> WarehouseView:
        warehouse = Warehouse(
            tenant_id=tenant_id,
            code=req.code.strip(),
            name=req.name.strip(),
            location=req.location,
            is_default=req.is_default,
        )
        self._session.add(warehouse)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                f"Warehouse code '{req.code}' already exists for tenant '{tenant_id}'.",
                details={"code": req.code},
            ) from exc
        await self._session.refresh(warehouse)
        return self._to_warehouse_view(warehouse)

    async def list_warehouses(self, tenant_id: str) -> list[WarehouseView]:
        stmt = (
            select(Warehouse)
            .where(Warehouse.tenant_id == tenant_id)
            .order_by(Warehouse.is_default.desc(), Warehouse.code.asc())
        )
        rows = (await self._session.scalars(stmt)).all()
        return [self._to_warehouse_view(w) for w in rows]

    async def create_sku(self, tenant_id: str, req: SKUCreateRequest) -> InternalSKUView:
        sku = ProductSKU(
            tenant_id=tenant_id,
            sku_code=req.sku_code.strip(),
            name=req.name.strip(),
            category=req.category,
            spec=req.spec,
            unit=req.unit,
            list_price=req.list_price,
            cost_price=req.cost_price,
            currency=req.currency.upper(),
            attributes=req.attributes,
        )
        self._session.add(sku)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                f"SKU code '{req.sku_code}' already exists for tenant '{tenant_id}'.",
                details={"sku_code": req.sku_code},
            ) from exc
        await self._session.refresh(sku)
        return self._to_internal_view(sku)

    async def get_public_sku(self, tenant_id: str, sku_id: str) -> PublicSKUView:
        stmt = select(*_PUBLIC_SKU_COLUMNS).where(
            ProductSKU.tenant_id == tenant_id,
            ProductSKU.id == sku_id,
        )
        row = (await self._session.execute(stmt)).mappings().one_or_none()
        if row is None:
            raise NotFoundError(f"SKU '{sku_id}' not found.")
        return PublicSKUView.model_validate(dict(row))

    async def list_public_skus(
        self,
        tenant_id: str,
        *,
        search: str | None = None,
        active_only: bool = True,
    ) -> list[PublicSKUView]:
        stmt = select(*_PUBLIC_SKU_COLUMNS).where(ProductSKU.tenant_id == tenant_id)
        if active_only:
            stmt = stmt.where(ProductSKU.is_active.is_(True))
        if search:
            pattern = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(
                    ProductSKU.sku_code.ilike(pattern),
                    ProductSKU.name.ilike(pattern),
                    ProductSKU.category.ilike(pattern),
                )
            )
        stmt = stmt.order_by(ProductSKU.sku_code.asc())
        rows = (await self._session.execute(stmt)).mappings().all()
        return [PublicSKUView.model_validate(dict(r)) for r in rows]

    async def get_internal_sku(self, tenant_id: str, sku_id: str) -> InternalSKUView:
        stmt = select(ProductSKU).where(
            ProductSKU.tenant_id == tenant_id,
            ProductSKU.id == sku_id,
        )
        sku = await self._session.scalar(stmt)
        if sku is None:
            raise NotFoundError(f"SKU '{sku_id}' not found.")
        return self._to_internal_view(sku)

    @staticmethod
    def _to_warehouse_view(warehouse: Warehouse) -> WarehouseView:
        return WarehouseView(
            id=warehouse.id,
            tenant_id=warehouse.tenant_id,
            code=warehouse.code,
            name=warehouse.name,
            location=warehouse.location,
            is_default=warehouse.is_default,
            is_active=warehouse.is_active,
            created_at=warehouse.created_at,
        )

    @staticmethod
    def _to_internal_view(sku: ProductSKU) -> InternalSKUView:
        return InternalSKUView(
            id=sku.id,
            tenant_id=sku.tenant_id,
            sku_code=sku.sku_code,
            name=sku.name,
            category=sku.category,
            spec=sku.spec,
            unit=sku.unit,
            list_price=sku.list_price,
            cost_price=sku.cost_price,
            currency=sku.currency,
            attributes=sku.attributes,
            is_active=sku.is_active,
            created_at=sku.created_at,
            updated_at=sku.updated_at,
        )

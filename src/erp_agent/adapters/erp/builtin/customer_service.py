"""Cross-platform customer identity graph and agreement/tier price resolver."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from erp_agent.core.exceptions import ConflictError, NotFoundError, ValidationError
from erp_agent.db.models import Customer, CustomerIdentity, CustomerPriceAgreement, ProductSKU
from erp_agent.ports.erp import (
    CustomerCreateRequest,
    CustomerIdentityBindRequest,
    CustomerIdentityView,
    CustomerProfileView,
    PriceAgreementCreateRequest,
    PriceAgreementView,
    ResolvedPriceView,
)


def _normalize_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class CustomerService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_customer(
        self, tenant_id: str, req: CustomerCreateRequest
    ) -> CustomerProfileView:
        customer = Customer(
            tenant_id=tenant_id,
            customer_code=req.customer_code.strip(),
            name=req.name.strip(),
            company_name=req.company_name,
            tier=req.tier.strip().lower(),
            tier_discount_rate=req.tier_discount_rate,
            phone=req.phone,
            email=req.email,
            tags=req.tags,
            metadata_json=req.metadata_json,
        )
        self._session.add(customer)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                f"Customer code '{req.customer_code}' already exists for tenant '{tenant_id}'.",
                details={"customer_code": req.customer_code},
            ) from exc
        await self._session.refresh(customer)
        return self._to_profile_view(customer)

    async def get_customer(self, tenant_id: str, customer_id: str) -> CustomerProfileView:
        stmt = (
            select(Customer)
            .where(
                Customer.tenant_id == tenant_id,
                Customer.id == customer_id,
            )
            .options(selectinload(Customer.identities))
            .execution_options(populate_existing=True)
        )
        customer = await self._session.scalar(stmt)
        if customer is None:
            raise NotFoundError(f"Customer '{customer_id}' not found.")
        return self._to_profile_view(customer)

    async def bind_customer_identity(
        self,
        tenant_id: str,
        customer_id: str,
        req: CustomerIdentityBindRequest,
    ) -> CustomerIdentityView:
        customer = await self._session.scalar(
            select(Customer).where(Customer.tenant_id == tenant_id, Customer.id == customer_id)
        )
        if customer is None:
            raise NotFoundError(f"Customer '{customer_id}' not found.")

        platform = req.platform.strip().lower()
        external_user_id = req.external_user_id.strip()

        existing = await self._session.scalar(
            select(CustomerIdentity).where(
                CustomerIdentity.tenant_id == tenant_id,
                CustomerIdentity.platform == platform,
                CustomerIdentity.external_user_id == external_user_id,
            )
        )
        if existing is not None:
            if existing.customer_id != customer_id:
                raise ConflictError(
                    "External identity is already bound to another customer in this tenant.",
                    details={
                        "platform": platform,
                        "external_user_id": external_user_id,
                    },
                )
            existing.external_union_id = req.external_union_id or existing.external_union_id
            existing.channel_account_id = req.channel_account_id or existing.channel_account_id
            existing.display_name = req.display_name or existing.display_name
            existing.is_verified = req.is_verified
            if req.raw_profile:
                existing.raw_profile = req.raw_profile
            await self._session.commit()
            await self._session.refresh(existing)
            return self._to_identity_view(existing)

        identity = CustomerIdentity(
            tenant_id=tenant_id,
            customer_id=customer_id,
            platform=platform,
            external_user_id=external_user_id,
            external_union_id=req.external_union_id,
            channel_account_id=req.channel_account_id,
            display_name=req.display_name,
            is_verified=req.is_verified,
            raw_profile=req.raw_profile,
        )
        self._session.add(identity)
        await self._session.commit()
        await self._session.refresh(identity)
        return self._to_identity_view(identity)

    async def resolve_customer_by_identity(
        self,
        tenant_id: str,
        *,
        platform: str,
        external_user_id: str,
    ) -> CustomerProfileView:
        stmt = (
            select(Customer)
            .join(CustomerIdentity, CustomerIdentity.customer_id == Customer.id)
            .where(
                Customer.tenant_id == tenant_id,
                CustomerIdentity.tenant_id == tenant_id,
                CustomerIdentity.platform == platform.strip().lower(),
                CustomerIdentity.external_user_id == external_user_id.strip(),
            )
            .options(selectinload(Customer.identities))
            .execution_options(populate_existing=True)
        )
        customer = await self._session.scalar(stmt)
        if customer is None:
            raise NotFoundError(
                f"No customer bound to {platform}:{external_user_id} in tenant '{tenant_id}'."
            )
        return self._to_profile_view(customer)

    async def create_price_agreement(
        self,
        tenant_id: str,
        customer_id: str,
        req: PriceAgreementCreateRequest,
    ) -> PriceAgreementView:
        if req.effective_from and req.effective_to and req.effective_from > req.effective_to:
            raise ValidationError("effective_from cannot be later than effective_to.")

        customer = await self._session.scalar(
            select(Customer.id).where(Customer.tenant_id == tenant_id, Customer.id == customer_id)
        )
        if customer is None:
            raise NotFoundError(f"Customer '{customer_id}' not found.")

        sku = await self._session.scalar(
            select(ProductSKU.id).where(
                ProductSKU.tenant_id == tenant_id, ProductSKU.id == req.sku_id
            )
        )
        if sku is None:
            raise NotFoundError(f"SKU '{req.sku_id}' not found.")

        agreement = CustomerPriceAgreement(
            tenant_id=tenant_id,
            customer_id=customer_id,
            sku_id=req.sku_id,
            agreed_price=req.agreed_price,
            currency=req.currency.upper(),
            min_qty=req.min_qty,
            priority=req.priority,
            effective_from=_normalize_dt(req.effective_from),
            effective_to=_normalize_dt(req.effective_to),
            notes=req.notes,
        )
        self._session.add(agreement)
        await self._session.commit()
        await self._session.refresh(agreement)
        return self._to_agreement_view(agreement)

    async def resolve_customer_price(
        self,
        tenant_id: str,
        *,
        customer_id: str,
        sku_id: str,
        quantity: int = 1,
        at_time: datetime | None = None,
    ) -> ResolvedPriceView:
        if quantity <= 0:
            raise ValidationError("quantity must be greater than zero.")

        customer = await self._session.scalar(
            select(Customer).where(Customer.tenant_id == tenant_id, Customer.id == customer_id)
        )
        if customer is None:
            raise NotFoundError(f"Customer '{customer_id}' not found.")

        # Explicitly project ONLY non-cost SKU fields
        sku_row = (
            await self._session.execute(
                select(
                    ProductSKU.id,
                    ProductSKU.sku_code,
                    ProductSKU.list_price,
                    ProductSKU.currency,
                ).where(
                    ProductSKU.tenant_id == tenant_id,
                    ProductSKU.id == sku_id,
                    ProductSKU.is_active.is_(True),
                )
            )
        ).one_or_none()
        if sku_row is None:
            raise NotFoundError(f"Active SKU '{sku_id}' not found.")

        now = _normalize_dt(at_time) or datetime.now(UTC)

        agreements = (
            await self._session.scalars(
                select(CustomerPriceAgreement)
                .where(
                    CustomerPriceAgreement.tenant_id == tenant_id,
                    CustomerPriceAgreement.customer_id == customer_id,
                    CustomerPriceAgreement.sku_id == sku_id,
                    CustomerPriceAgreement.is_active.is_(True),
                    CustomerPriceAgreement.min_qty <= quantity,
                )
                .order_by(
                    CustomerPriceAgreement.priority.desc(),
                    CustomerPriceAgreement.min_qty.desc(),
                    CustomerPriceAgreement.agreed_price.asc(),
                )
            )
        ).all()

        matched: CustomerPriceAgreement | None = None
        for ag in agreements:
            eff_from = _normalize_dt(ag.effective_from)
            eff_to = _normalize_dt(ag.effective_to)
            if eff_from is not None and now < eff_from:
                continue
            if eff_to is not None and now > eff_to:
                continue
            matched = ag
            break

        list_price = Decimal(sku_row.list_price)
        if matched is not None:
            unit_price = Decimal(matched.agreed_price)
            source = "agreement"
            agreement_id = matched.id
            currency = matched.currency
        elif Decimal(customer.tier_discount_rate) < Decimal("1"):
            unit_price = (list_price * Decimal(customer.tier_discount_rate)).quantize(
                Decimal("0.0001")
            )
            source = "tier"
            agreement_id = None
            currency = sku_row.currency
        else:
            unit_price = list_price
            source = "list"
            agreement_id = None
            currency = sku_row.currency

        line_total = (unit_price * Decimal(quantity)).quantize(Decimal("0.0001"))
        return ResolvedPriceView(
            tenant_id=tenant_id,
            customer_id=customer_id,
            sku_id=sku_row.id,
            sku_code=sku_row.sku_code,
            quantity=quantity,
            unit_price=unit_price,
            line_total=line_total,
            currency=currency,
            price_source=source,
            agreement_id=agreement_id,
            list_price=list_price,
        )

    @classmethod
    def _to_identity_view(cls, identity: CustomerIdentity) -> CustomerIdentityView:
        return CustomerIdentityView(
            id=identity.id,
            tenant_id=identity.tenant_id,
            customer_id=identity.customer_id,
            platform=identity.platform,
            external_user_id=identity.external_user_id,
            external_union_id=identity.external_union_id,
            channel_account_id=identity.channel_account_id,
            display_name=identity.display_name,
            is_verified=identity.is_verified,
            created_at=identity.created_at,
        )

    @classmethod
    def _to_profile_view(cls, customer: Customer) -> CustomerProfileView:
        return CustomerProfileView(
            id=customer.id,
            tenant_id=customer.tenant_id,
            customer_code=customer.customer_code,
            name=customer.name,
            company_name=customer.company_name,
            tier=customer.tier,
            tier_discount_rate=customer.tier_discount_rate,
            phone=customer.phone,
            email=customer.email,
            tags=list(customer.tags or []),
            identities=[cls._to_identity_view(i) for i in customer.identities],
            created_at=customer.created_at,
            updated_at=customer.updated_at,
        )

    @staticmethod
    def _to_agreement_view(ag: CustomerPriceAgreement) -> PriceAgreementView:
        return PriceAgreementView(
            id=ag.id,
            tenant_id=ag.tenant_id,
            customer_id=ag.customer_id,
            sku_id=ag.sku_id,
            agreed_price=ag.agreed_price,
            currency=ag.currency,
            min_qty=ag.min_qty,
            priority=ag.priority,
            effective_from=ag.effective_from,
            effective_to=ag.effective_to,
            is_active=ag.is_active,
            notes=ag.notes,
            created_at=ag.created_at,
        )

"""FastAPI dependency injection for multi-tenancy, ERP connectors, and internal auth."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.core.config import Settings, get_settings
from erp_agent.core.exceptions import UnauthorizedError
from erp_agent.core.tenant import validate_tenant_id
from erp_agent.db.session import get_db_session
from erp_agent.ports.erp import BaseERPConnector
from erp_agent.ports.registry import erp_registry


def get_tenant_id(
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-ID")] = None,
    settings: Settings = Depends(get_settings),
) -> str:
    return validate_tenant_id(x_tenant_id or settings.default_tenant_id)


def require_internal_auth(
    x_internal_api_key: Annotated[str | None, Header(alias="X-Internal-API-Key")] = None,
    settings: Settings = Depends(get_settings),
) -> None:
    if not x_internal_api_key or not hmac.compare_digest(
        x_internal_api_key, settings.internal_api_key
    ):
        raise UnauthorizedError(
            "Valid X-Internal-API-Key header is required for internal endpoints."
        )


def get_erp_connector(
    session: AsyncSession = Depends(get_db_session),
    x_erp_provider: Annotated[str, Header(alias="X-ERP-Provider")] = "builtin",
) -> BaseERPConnector:
    return erp_registry.create(x_erp_provider, session=session)

"""Multi-tenant context helpers."""

from __future__ import annotations

import re
from contextvars import ContextVar

from erp_agent.core.exceptions import ValidationError

_TENANT_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
_current_tenant: ContextVar[str | None] = ContextVar("current_tenant", default=None)


def validate_tenant_id(tenant_id: str) -> str:
    cleaned = tenant_id.strip()
    if not _TENANT_ID_PATTERN.match(cleaned):
        raise ValidationError(
            "Invalid tenant_id format; must match ^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$.",
            details={"tenant_id": tenant_id},
        )
    return cleaned


def set_current_tenant(tenant_id: str) -> None:
    _current_tenant.set(validate_tenant_id(tenant_id))


def get_current_tenant() -> str | None:
    return _current_tenant.get()

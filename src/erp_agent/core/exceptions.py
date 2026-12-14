"""Domain exception hierarchy with consistent HTTP status mapping."""

from __future__ import annotations


class ERPAgentError(Exception):
    """Base domain exception."""

    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFoundError(ERPAgentError):
    status_code = 404
    error_code = "NOT_FOUND"


class ConflictError(ERPAgentError):
    status_code = 409
    error_code = "CONFLICT"


class ValidationError(ERPAgentError):
    status_code = 422
    error_code = "VALIDATION_ERROR"


class UnauthorizedError(ERPAgentError):
    status_code = 401
    error_code = "UNAUTHORIZED"


class ForbiddenError(ERPAgentError):
    status_code = 403
    error_code = "FORBIDDEN"


class TenantIsolationError(ForbiddenError):
    error_code = "TENANT_ISOLATION_VIOLATION"


class InsufficientStockError(ConflictError):
    error_code = "INSUFFICIENT_STOCK"


class OptimisticLockError(ConflictError):
    error_code = "OPTIMISTIC_LOCK_CONFLICT"


class IdempotencyConflictError(ConflictError):
    error_code = "IDEMPOTENCY_CONFLICT"


class ImmutableLedgerError(ForbiddenError):
    error_code = "IMMUTABLE_LEDGER_VIOLATION"


class InvalidOrderTransitionError(ConflictError):
    error_code = "INVALID_ORDER_TRANSITION"


class OverShipmentError(ConflictError):
    error_code = "OVER_SHIPMENT"


class AdapterNotRegisteredError(NotFoundError):
    error_code = "ADAPTER_NOT_REGISTERED"

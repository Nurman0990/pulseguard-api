from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse


class DomainError(Exception):
    """Base domain exception raised by the service layer."""

    status_code: int = status.HTTP_400_BAD_REQUEST
    error_code: str = "domain_error"

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if error_code is not None:
            self.error_code = error_code
        if status_code is not None:
            self.status_code = status_code
        self.details = details


class NotFoundError(DomainError):
    """Raised when a requested domain entity does not exist."""

    status_code = status.HTTP_404_NOT_FOUND
    error_code = "not_found"


class ConflictError(DomainError):
    """Raised on state conflicts or duplicate idempotency keys."""

    status_code = status.HTTP_409_CONFLICT
    error_code = "conflict"


class UnauthorizedError(DomainError):
    """Raised when authentication or signature verification fails."""

    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "unauthorized"


class ForbiddenError(DomainError):
    """Raised when an actor is not permitted to perform an action."""

    status_code = status.HTTP_403_FORBIDDEN
    error_code = "forbidden"


class ValidationError(DomainError):
    """Raised when domain-level invariants are violated."""

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_code = "validation_error"


class GoneError(DomainError):
    """Raised when a time-bounded resource such as a security challenge has expired."""

    status_code = status.HTTP_410_GONE
    error_code = "gone"


class ServiceUnavailableError(DomainError):
    """Raised when a required downstream dependency is unavailable."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "service_unavailable"


async def domain_exception_handler(_request: Request, exc: DomainError) -> JSONResponse:
    """Translate a DomainError into a structured JSON HTTP response."""
    payload: dict[str, Any] = {
        "error": {
            "code": exc.error_code,
            "message": exc.message,
        }
    }
    if exc.details is not None:
        payload["error"]["details"] = exc.details
    return JSONResponse(status_code=exc.status_code, content=payload)


def register_exception_handlers(app: FastAPI) -> None:
    """Register global domain exception handlers on the FastAPI application."""
    app.add_exception_handler(DomainError, domain_exception_handler)  # type: ignore[arg-type]

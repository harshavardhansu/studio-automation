"""The current request and the tenant the current work is done for."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID


@dataclass
class RequestScope:
    """State of one HTTP request.

    FastAPI runs dependencies and endpoints in worker threads with *copies* of the context, so
    values set in one are invisible to the other. They all share this one object instead.
    """

    client_ip: str | None = None
    claims: dict[str, Any] | None = None
    tenant_id: UUID | None = None
    cache: dict[Any, Any] = field(default_factory=dict)


_request: ContextVar[RequestScope | None] = ContextVar("studio_request", default=None)
_override: ContextVar[tuple[UUID | None] | None] = ContextVar("studio_tenant_override", default=None)


def current_request() -> RequestScope | None:
    return _request.get()


@contextmanager
def request_scope(scope: RequestScope) -> Iterator[RequestScope]:
    token = _request.set(scope)
    try:
        yield scope
    finally:
        _request.reset(token)


def client_ip() -> str | None:
    """The client address as seen by the server; forwarded headers are not trusted."""
    scope = _request.get()
    return scope.client_ip if scope else None


class TenantContext:
    """The tenant the current work acts for.

    Every transaction is stamped with this tenant (``app.tenant_id``), and PostgreSQL row-level
    security exposes only that tenant's rows. With no tenant, tenant tables appear empty. A
    request's tenant is set only after the caller's membership has been verified.
    """

    @staticmethod
    def current() -> UUID | None:
        override = _override.get()
        if override is not None:
            return override[0]
        scope = _request.get()
        return scope.tenant_id if scope else None

    @staticmethod
    def require() -> UUID:
        tenant_id = TenantContext.current()
        if tenant_id is None:
            raise RuntimeError("No tenant context is established for this operation")
        return tenant_id

    @staticmethod
    @contextmanager
    def run_as(tenant_id: UUID | None) -> Iterator[None]:
        """Acts as the given tenant (None: platform scope), restoring the previous one afterwards."""
        token = _override.set((tenant_id,))
        try:
            yield
        finally:
            _override.reset(token)

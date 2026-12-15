"""Shared FastAPI dependencies: the one place a request's tenant is decided and enforced."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Header, Path, Request

from app.db.tenancy import tenant_transaction
from app.errors import NotFound, Unauthorized
from app.logging import tenant_var
from app.tenants import Tenant


async def require_tenant(
    request: Request,
    tenant: str = Path(...),
    x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
) -> Tenant:
    """Resolve the caller's tenant from the API key and check it owns the path.

    1. No key or an unknown key -> 401, checked first (even for a nonsense tenant in the path).
    2. The key's tenant differs from the path -> 404, before any database access, with the same body
       as any other "not found", so callers can't learn whether another tenant or its data exists.

    `async` on purpose: it runs in the request's own task, so the tenant context variable it sets is
    visible to sync endpoints that FastAPI runs in its thread pool.
    """
    caller = request.app.state.tenants.tenant_for_key(x_api_key)
    if caller is None:
        raise Unauthorized("Send a valid API key in the X-Api-Key header.")
    if caller.id != tenant:
        raise NotFound("No such resource.")
    tenant_var.set(caller.id)
    request.state.tenant = caller.id
    return caller


def tenant_tx(request: Request, tenant: Tenant = Depends(require_tenant)) -> Iterator[psycopg.Connection]:
    """A connection inside one transaction scoped to the caller's tenant (row-level security).

    If the endpoint raises, the transaction rolls back: nothing half-done is ever committed.
    """
    with tenant_transaction(request.app.state.pool, tenant.id) as conn:
        yield conn


def tenant_router(**kwargs) -> APIRouter:
    """Every tenant-scoped route is mounted on a router from here, so none can skip require_tenant."""
    return APIRouter(prefix="/v1/tenants/{tenant}", dependencies=[Depends(require_tenant)], **kwargs)


_ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]


def tenant_fallback_router() -> APIRouter:
    """Mounted last: any unmatched path under /v1/tenants/{tenant}/ still passes require_tenant
    (401 without a valid key) before answering 404, so unauthenticated callers can't map which
    routes exist."""
    router = tenant_router()

    @router.api_route("/{rest:path}", methods=_ALL_METHODS, include_in_schema=False)
    def no_such_route() -> None:
        raise NotFound("No such resource.")

    return router


# Annotated shorthands so every route reads the same way: `tenant: CurrentTenant, conn: TenantConnection`.
CurrentTenant = Annotated[Tenant, Depends(require_tenant)]
TenantConnection = Annotated[psycopg.Connection, Depends(tenant_tx)]

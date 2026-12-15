"""Bonus: switch the version readers see, and switch back."""
from fastapi import Depends, Request

from app.api.deps import require_tenant, tenant_router
from app.services import activation
from app.tenants import Tenant

router = tenant_router(tags=["activation"])


@router.post("/datasets/{dataset}/versions/{version}/activate")
def activate(dataset: str, version: int, request: Request, tenant: Tenant = Depends(require_tenant)):
    # Manages its own transactions: it may build first, then switches in one short transaction.
    return activation.activate(request.app.state.pool, tenant, dataset, version)


@router.post("/datasets/{dataset}/versions/{version}/rollback")
def rollback(dataset: str, version: int, request: Request, tenant: Tenant = Depends(require_tenant)):
    return activation.rollback(request.app.state.pool, tenant, dataset, version)

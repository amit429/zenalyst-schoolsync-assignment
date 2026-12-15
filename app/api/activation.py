"""Bonus: switch the version readers see, and switch back."""
from typing import Any

from fastapi import Request

from app.api.deps import CurrentTenant, tenant_router
from app.services import activation

router = tenant_router(tags=["activation"])


# These manage their own transactions (activation may build first, then switch in one short transaction),
# so they take the pool rather than the request's connection.
@router.post("/datasets/{dataset}/versions/{version}/activate")
def activate(dataset: str, version: int, request: Request, tenant: CurrentTenant) -> dict[str, Any]:
    return activation.activate(request.app.state.pool, tenant, dataset, version)


@router.post("/datasets/{dataset}/versions/{version}/rollback")
def rollback(dataset: str, version: int, request: Request, tenant: CurrentTenant) -> dict[str, Any]:
    return activation.rollback(request.app.state.pool, tenant, dataset, version)

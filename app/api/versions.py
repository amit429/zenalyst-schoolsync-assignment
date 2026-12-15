"""Saved versions of a dataset's design."""
from typing import Any

from app.api.deps import CurrentTenant, TenantConnection, tenant_router
from app.services import versions

router = tenant_router(tags=["versions"])


@router.get("/datasets/{dataset}/versions")
def list_versions(dataset: str, tenant: CurrentTenant, conn: TenantConnection) -> dict[str, Any]:
    return versions.list_versions(conn, tenant, dataset)


@router.get("/datasets/{dataset}/versions/{version}")
def get_version(dataset: str, version: int, tenant: CurrentTenant, conn: TenantConnection) -> dict[str, Any]:
    return versions.get_version(conn, tenant, dataset, version)

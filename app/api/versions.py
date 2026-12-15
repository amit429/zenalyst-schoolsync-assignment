"""Saved versions of a dataset's design."""
from fastapi import Depends

from app.api.deps import require_tenant, tenant_router, tenant_tx
from app.db import raw_rows, versions_repo
from app.errors import NotFound
from app.tenants import Tenant

router = tenant_router(tags=["versions"])


@router.get("/datasets/{dataset}/versions")
def list_versions(dataset: str, tenant: Tenant = Depends(require_tenant), conn=Depends(tenant_tx)):
    _require_dataset(conn, tenant, dataset)
    return {"dataset": dataset, "versions": [v.summary() for v in versions_repo.list_versions(conn, tenant, dataset)]}


@router.get("/datasets/{dataset}/versions/{version}")
def get_version(dataset: str, version: int, tenant: Tenant = Depends(require_tenant), conn=Depends(tenant_tx)):
    _require_dataset(conn, tenant, dataset)
    saved = versions_repo.get(conn, tenant, dataset, version)
    if saved is None:
        raise NotFound(f"Dataset {dataset!r} has no version {version}.")
    return saved.detail(dataset)


def _require_dataset(conn, tenant: Tenant, dataset: str) -> None:
    if not raw_rows.dataset_exists(conn, tenant, dataset):
        raise NotFound(f"Dataset {dataset!r} has no raw rows for this tenant.")

"""Clean rows and rejected values, page by page."""
from fastapi import Depends, Query
from fastapi.responses import Response

from app.api.deps import require_tenant, tenant_router, tenant_tx
from app.services import reads
from app.tenants import Tenant

router = tenant_router(tags=["reads"])


@router.get("/datasets/{dataset}/rows")
def get_rows(dataset: str, version: int | None = None, limit: int = Query(100, ge=1, le=1000),
             cursor: str | None = None, tenant: Tenant = Depends(require_tenant), conn=Depends(tenant_tx)):
    body = reads.rows_page(conn, tenant, dataset, version, limit, cursor)
    return Response(content=body, media_type="application/json")


@router.get("/datasets/{dataset}/rejected")
def get_rejected(dataset: str, version: int, limit: int = Query(100, ge=1, le=1000), cursor: str | None = None,
                 tenant: Tenant = Depends(require_tenant), conn=Depends(tenant_tx)):
    return reads.rejected_page(conn, tenant, dataset, version, limit, cursor)

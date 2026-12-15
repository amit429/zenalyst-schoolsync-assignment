"""Clean rows and rejected values, page by page."""
from typing import Any

from fastapi import Query
from fastapi.responses import Response

from app.api.deps import CurrentTenant, TenantConnection, tenant_router
from app.services import reads

router = tenant_router(tags=["reads"])


@router.get("/datasets/{dataset}/rows")
def get_rows(dataset: str, tenant: CurrentTenant, conn: TenantConnection, version: int | None = None,
             limit: int = Query(100, ge=1, le=1000), cursor: str | None = None) -> Response:
    # The body is assembled from JSON that PostgreSQL produced (exact decimals), so it is returned as-is.
    body = reads.rows_page(conn, tenant, dataset, version, limit, cursor)
    return Response(content=body, media_type="application/json")


@router.get("/datasets/{dataset}/rejected")
def get_rejected(dataset: str, version: int, tenant: CurrentTenant, conn: TenantConnection,
                 limit: int = Query(100, ge=1, le=1000), cursor: str | None = None) -> dict[str, Any]:
    return reads.rejected_page(conn, tenant, dataset, version, limit, cursor)

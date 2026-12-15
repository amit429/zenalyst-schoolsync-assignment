"""Build endpoints: start a build (202 + job id) and follow its progress."""
from typing import Any

from fastapi import Request
from pydantic import BaseModel, StrictInt

from app.api.deps import CurrentTenant, TenantConnection, tenant_router
from app.services import builds

router = tenant_router(tags=["builds"])


class BuildIn(BaseModel):
    version: StrictInt


@router.post("/datasets/{dataset}/builds", status_code=202)
def start_build(dataset: str, body: BuildIn, request: Request, tenant: CurrentTenant) -> dict[str, Any]:
    # enqueue_build commits its own transaction, so the worker we wake can already see the job.
    job = builds.enqueue_build(request.app.state.pool, tenant, dataset, body.version)
    if request.app.state.worker is not None:
        request.app.state.worker.wake()
    return {"job_id": str(job.job_id)}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, tenant: CurrentTenant, conn: TenantConnection) -> dict[str, Any]:
    return builds.get_job(conn, tenant, job_id)

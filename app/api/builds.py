"""Build endpoints: start a build (202 + job id) and follow its progress."""
import uuid

from fastapi import Depends, Request
from pydantic import BaseModel, StrictInt

from app.api.deps import require_tenant, tenant_router, tenant_tx
from app.db import jobs_repo
from app.errors import NotFound
from app.services import builds
from app.tenants import Tenant

router = tenant_router(tags=["builds"])


class BuildIn(BaseModel):
    version: StrictInt


@router.post("/datasets/{dataset}/builds", status_code=202)
def start_build(dataset: str, body: BuildIn, request: Request, tenant: Tenant = Depends(require_tenant)):
    # enqueue_build commits its own transaction, so the worker we wake can already see the job.
    job = builds.enqueue_build(request.app.state.pool, tenant, dataset, body.version)
    worker = request.app.state.worker
    if worker is not None:
        worker.wake()
    return {"job_id": str(job.job_id)}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, tenant: Tenant = Depends(require_tenant), conn=Depends(tenant_tx)):
    try:
        parsed = uuid.UUID(job_id)
    except ValueError:
        raise NotFound(f"No job {job_id!r}.") from None
    job = jobs_repo.get(conn, tenant, parsed)
    if job is None:
        raise NotFound(f"No job {job_id!r}.")
    return job.to_dict()

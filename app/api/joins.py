"""Can two clean tables be joined safely?"""
from fastapi import Depends
from pydantic import BaseModel, StrictInt

from app.api.deps import require_tenant, tenant_router, tenant_tx
from app.rules.model import Meaning
from app.services import joins
from app.tenants import Tenant

router = tenant_router(tags=["joins"])


class JoinSide(BaseModel):
    dataset: str
    column: Meaning
    version: StrictInt | None = None


class JoinIn(BaseModel):
    left: JoinSide
    right: JoinSide


@router.post("/joins/check")
def check_join(body: JoinIn, tenant: Tenant = Depends(require_tenant), conn=Depends(tenant_tx)):
    return joins.check_join(conn, tenant, body.left.model_dump(mode="json"), body.right.model_dump(mode="json"))

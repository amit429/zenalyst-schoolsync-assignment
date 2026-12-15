"""Can two clean tables be joined safely?"""
from typing import Any

from pydantic import BaseModel, StrictInt

from app.api.deps import CurrentTenant, TenantConnection, tenant_router
from app.rules.model import Meaning
from app.services import joins

router = tenant_router(tags=["joins"])


class JoinSide(BaseModel):
    dataset: str
    column: Meaning
    version: StrictInt | None = None


class JoinIn(BaseModel):
    left: JoinSide
    right: JoinSide


@router.post("/joins/check")
def check_join(body: JoinIn, tenant: CurrentTenant, conn: TenantConnection) -> dict[str, Any]:
    return joins.check_join(conn, tenant, body.left.model_dump(mode="json"), body.right.model_dump(mode="json"))

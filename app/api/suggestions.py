"""Suggestion endpoints. HTTP only: parse, delegate to services.suggestions, return its result."""
from fastapi import Depends

from app.api.deps import require_tenant, tenant_router, tenant_tx
from app.api.schemas import ApprovalIn, SuggestionIn
from app.services import suggestions
from app.tenants import Tenant

router = tenant_router(tags=["suggestions"])


@router.post("/suggestions", status_code=201)
def submit_suggestion(body: SuggestionIn, tenant: Tenant = Depends(require_tenant), conn=Depends(tenant_tx)):
    return suggestions.submit(conn, tenant, body)


@router.get("/suggestions/{suggestion_id}")
def get_suggestion(suggestion_id: str, tenant: Tenant = Depends(require_tenant), conn=Depends(tenant_tx)):
    return suggestions.get(conn, tenant, suggestion_id)


@router.post("/suggestions/{suggestion_id}/approve")
def approve_suggestion(suggestion_id: str, body: ApprovalIn | None = None, tenant: Tenant = Depends(require_tenant),
                       conn=Depends(tenant_tx)):
    # Every Approval field is optional, so no body at all means "approve as is".
    return suggestions.approve(conn, tenant, suggestion_id, body or ApprovalIn())

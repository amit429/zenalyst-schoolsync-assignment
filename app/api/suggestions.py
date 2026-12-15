"""Suggestion endpoints. HTTP only: convert the request body to domain values, call the service."""
from typing import Any

from app.api.deps import CurrentTenant, TenantConnection, tenant_router
from app.api.schemas import ApprovalIn, SuggestionIn
from app.services import suggestions

router = tenant_router(tags=["suggestions"])


@router.post("/suggestions", status_code=201)
def submit_suggestion(body: SuggestionIn, tenant: CurrentTenant, conn: TenantConnection) -> dict[str, Any]:
    columns = [column.to_column() for column in body.columns]
    return suggestions.submit(conn, tenant, body.dataset, columns, claimed_tenant=body.tenant_id)


@router.get("/suggestions/{suggestion_id}")
def get_suggestion(suggestion_id: str, tenant: CurrentTenant, conn: TenantConnection) -> dict[str, Any]:
    return suggestions.get(conn, tenant, suggestion_id)


@router.post("/suggestions/{suggestion_id}/approve")
def approve_suggestion(suggestion_id: str, tenant: CurrentTenant, conn: TenantConnection,
                       body: ApprovalIn | None = None) -> dict[str, Any]:
    body = body or ApprovalIn()  # every Approval field is optional: no body means "approve as is"
    # Only the fields the person actually sent (exclude_unset), as plain JSON values.
    overrides = [override.model_dump(mode="json", exclude_unset=True) for override in body.columns]
    return suggestions.approve(conn, tenant, suggestion_id, overrides, approved_by=body.approved_by)

"""Check AI suggestions against raw rows, approve them, and save approved designs as versions.

Every function runs inside the request's transaction (api.deps.tenant_tx). For one dataset, the whole
sequence "measure checks -> compare with the latest version -> save" runs under a per-dataset advisory
lock, so two concurrent saves can't both become the same version number and change_type is always
computed against the true latest version (architecture decision D6).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import Any

import psycopg

from app.api.schemas import MAX_COLUMNS, ApprovalIn, SuggestionIn
from app.db import raw_rows, suggestions_repo, versions_repo
from app.db.check_sql import run_checks
from app.db.locks import lock_dataset
from app.errors import Conflict, NotFound, Unprocessable
from app.rules.checks import CheckResult, data_checks_pass, decide, evaluate
from app.rules.model import ColumnType, Design, DesignError, Meaning, validate_design
from app.rules.versions import ChangeAssessment, compare, design_hash
from app.tenants import Tenant
from app.db.versions_repo import SavedVersion


@dataclass(frozen=True)
class Assessment:
    checks: list[CheckResult]
    latest: SavedVersion | None
    change: ChangeAssessment


def submit(conn: psycopg.Connection, tenant: Tenant, body: SuggestionIn) -> dict[str, Any]:
    """POST /suggestions: check, decide, and save at once if approved."""
    if body.tenant_id is not None and body.tenant_id != tenant.id:
        raise Unprocessable(f"tenant_id {body.tenant_id!r} doesn't match this tenant's path; omit it or fix it.",
                            code="invalid_suggestion")
    design = _valid_design([c.to_column() for c in body.columns])
    if not raw_rows.dataset_exists(conn, tenant, body.dataset):
        raise NotFound(f"Dataset {body.dataset!r} has no raw rows for this tenant.")

    lock_dataset(conn, tenant, body.dataset, "registry")
    assessment = _assess(conn, tenant, body.dataset, design)
    decision = decide(assessment.checks, assessment.change.needs_person)

    suggestion_id = uuid.uuid4()
    result = _result(suggestion_id, body.dataset, decision, None, assessment)
    # The suggestion row goes in first: a saved version references it.
    suggestions_repo.insert(conn, tenant, suggestion_id, body.dataset, design, decision, result)
    if decision == "approved":
        version = _save_version(conn, tenant, body.dataset, design, assessment, suggestion_id)
        result = _result(suggestion_id, body.dataset, decision, version, assessment)
        suggestions_repo.update(conn, tenant, suggestion_id, design=design, decision=decision, result=result,
                                version=version)
    return result


def get(conn: psycopg.Connection, tenant: Tenant, suggestion_id: str) -> dict[str, Any]:
    return _load(conn, tenant, suggestion_id).result


def approve(conn: psycopg.Connection, tenant: Tenant, suggestion_id: str, body: ApprovalIn) -> dict[str, Any]:
    """POST /suggestions/{id}/approve: merge a person's column fixes, re-check, then save.

    Data checks must pass now (else 409 with the new result, nothing saved: the request's transaction
    rolls back). Judgement checks (leading_zeros, date_ambiguous) and changes that need a person are
    accepted by this approval.
    """
    stored = _load(conn, tenant, suggestion_id)
    if stored.decision == "approved":
        raise Conflict(f"Suggestion {suggestion_id} is already approved as version {stored.version}.",
                       code="already_approved")
    if stored.decision == "rejected":
        raise Conflict("A rejected suggestion names columns the data doesn't have; submit a corrected suggestion.",
                       code="not_reviewable")

    design = _valid_design(_merge(stored.design, body))
    lock_dataset(conn, tenant, stored.dataset, "registry")
    assessment = _assess(conn, tenant, stored.dataset, design)
    if not data_checks_pass(assessment.checks):
        failing = [c for c in assessment.checks if not c.passed and c.check not in ("leading_zeros", "date_ambiguous")]
        result = _result(stored.id, stored.dataset, "needs_review", None, assessment)
        raise Conflict(f"These checks still fail and can't be approved: {_describe(failing)}. "
                       "Fix those columns and approve again.", code="checks_failed", extra={"result": result})

    version = _save_version(conn, tenant, stored.dataset, design, assessment, stored.id)
    result = _result(stored.id, stored.dataset, "approved", version, assessment)
    suggestions_repo.update(conn, tenant, stored.id, design=design, decision="approved", result=result,
                            version=version, approved_by=body.approved_by)
    return result


# -- internals --------------------------------------------------------------------------------------------

def _valid_design(columns: list) -> Design:
    if len(columns) > MAX_COLUMNS:
        raise Unprocessable(f"A design can have at most {MAX_COLUMNS} columns (got {len(columns)}).",
                            code="invalid_suggestion")
    try:
        validate_design(columns)
    except DesignError as exc:
        raise Unprocessable(" ".join(exc.problems), code="invalid_suggestion") from None
    return tuple(columns)


def _assess(conn: psycopg.Connection, tenant: Tenant, dataset: str, design: Design) -> Assessment:
    checks = evaluate(design, run_checks(conn, tenant, dataset, design))
    latest = versions_repo.latest(conn, tenant, dataset)
    return Assessment(checks, latest, compare(latest.design if latest else None, design))


def _save_version(conn: psycopg.Connection, tenant: Tenant, dataset: str, design: Design, assessment: Assessment,
                  suggestion_id: uuid.UUID) -> int:
    """Save as the next version, or return the latest one if the design is identical (no new version)."""
    if assessment.change.change_type is None:
        return assessment.latest.version
    number = assessment.latest.version + 1 if assessment.latest else 1
    versions_repo.insert(conn, tenant, dataset, number, design, design_hash(design), assessment.change.change_type,
                         suggestion_id)
    return number


def _result(suggestion_id: uuid.UUID, dataset: str, decision: str, version: int | None,
            assessment: Assessment) -> dict[str, Any]:
    """The openapi SuggestionResult."""
    return {"suggestion_id": str(suggestion_id), "dataset": dataset, "decision": decision, "version": version,
            "change_type": assessment.change.change_type, "checks": [c.to_dict() for c in assessment.checks]}


def _load(conn: psycopg.Connection, tenant: Tenant, suggestion_id: str) -> suggestions_repo.StoredSuggestion:
    try:
        parsed = uuid.UUID(suggestion_id)
    except ValueError:
        parsed = None  # a malformed id is simply not found: no hint about id formats
    stored = suggestions_repo.get(conn, tenant, parsed) if parsed else None
    if stored is None:
        raise NotFound(f"No suggestion {suggestion_id!r}.")
    return stored


def _merge(design: Design, body: ApprovalIn) -> list:
    """Apply only the fields the person actually sent, matched by source_name."""
    by_name = {column.source_name: column for column in design}
    for override in body.columns:
        if override.source_name not in by_name:
            raise Unprocessable(f"Column {override.source_name!r} isn't in this suggestion; an approval can only "
                                "change existing columns.", code="invalid_approval")
        changes = {field: getattr(override, field) for field in override.model_fields_set if field != "source_name"}
        if "empty_values" in changes:
            changes["empty_values"] = tuple(changes["empty_values"] or ())
        if "meaning" in changes:
            changes["meaning"] = Meaning(changes["meaning"])
        if "type" in changes:
            changes["type"] = ColumnType(changes["type"])
        by_name[override.source_name] = replace(by_name[override.source_name], **changes)
    return [by_name[column.source_name] for column in design]


def _describe(checks: list[CheckResult]) -> str:
    parts = []
    for c in checks:
        where = f" on {c.column!r}" if c.column else ""
        example = ""
        if c.sample_rows:
            first = c.sample_rows[0]
            example = f", e.g. {first['source_file']} row {first['source_row']}"
        parts.append(f"{c.check}{where} ({c.failed} of {c.checked}{example})")
    return "; ".join(parts)

"""Check AI suggestions against raw rows, approve them, and save approved designs as versions.

Every function runs inside the request's transaction (api.deps.tenant_tx). For one dataset, the whole
sequence "measure checks -> compare with the latest version -> save" runs under a per-dataset advisory
lock, so two concurrent saves can't both become the same version number and change_type is always
computed against the true latest version (architecture decision D6).
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import psycopg

from app.db import raw_rows, suggestions_repo, versions_repo
from app.db.check_sql import run_checks
from app.db.locks import lock_dataset
from app.db.versions_repo import SavedVersion
from app.errors import Conflict, NotFound, Unprocessable
from app.rules.checks import DATA_CHECKS, CheckResult, data_checks_pass, decide, evaluate
from app.rules.model import Column, Design, DesignError, apply_overrides, validate_design
from app.rules.versions import ChangeAssessment, compare, design_hash
from app.tenants import Tenant


@dataclass(frozen=True)
class Assessment:
    checks: list[CheckResult]
    latest: SavedVersion | None
    change: ChangeAssessment


def submit(conn: psycopg.Connection, tenant: Tenant, dataset: str, columns: Sequence[Column],
           claimed_tenant: str | None = None) -> dict[str, Any]:
    """POST /suggestions: check, decide, and save at once if approved.

    `claimed_tenant` is the optional tenant_id in the request body; it must match the caller's tenant."""
    if claimed_tenant is not None and claimed_tenant != tenant.id:
        raise Unprocessable(f"tenant_id {claimed_tenant!r} doesn't match this tenant's path; omit it or fix it.",
                            code="invalid_suggestion")
    design = _valid_design(columns)
    if not raw_rows.dataset_exists(conn, tenant, dataset):
        raise NotFound(f"Dataset {dataset!r} has no raw rows for this tenant.")

    lock_dataset(conn, tenant, dataset, "registry")
    assessment = _assess(conn, tenant, dataset, design)
    decision = decide(assessment.checks, assessment.change.needs_person)

    suggestion_id = uuid.uuid4()
    result = _result(suggestion_id, dataset, decision, None, assessment)
    # The suggestion row goes in first: a saved version references it.
    suggestions_repo.insert(conn, tenant, suggestion_id, dataset, design, decision, result)
    if decision == "approved":
        version = _save_version(conn, tenant, dataset, design, assessment, suggestion_id)
        result = _result(suggestion_id, dataset, decision, version, assessment)
        suggestions_repo.update(conn, tenant, suggestion_id, design=design, decision=decision, result=result,
                                version=version)
    return result


def get(conn: psycopg.Connection, tenant: Tenant, suggestion_id: str) -> dict[str, Any]:
    return _load(conn, tenant, suggestion_id).result


def approve(conn: psycopg.Connection, tenant: Tenant, suggestion_id: str, overrides: Sequence[Mapping[str, Any]],
            approved_by: str | None = None) -> dict[str, Any]:
    """POST /suggestions/{id}/approve: merge a person's column fixes, re-check, then save.

    `overrides` are dicts holding only the fields the person sent (see rules.model.apply_overrides).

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

    try:
        merged = apply_overrides(stored.design, overrides)
    except DesignError as exc:
        raise Unprocessable(" ".join(exc.problems), code="invalid_approval") from None
    design = _valid_design(merged)
    lock_dataset(conn, tenant, stored.dataset, "registry")
    assessment = _assess(conn, tenant, stored.dataset, design)
    if not data_checks_pass(assessment.checks):
        failing = [c for c in assessment.checks if not c.passed and c.check in DATA_CHECKS]
        result = _result(stored.id, stored.dataset, "needs_review", None, assessment)
        raise Conflict(f"These checks still fail and can't be approved: {_describe(failing)}. "
                       "Fix those columns and approve again.", code="checks_failed", extra={"result": result})

    version = _save_version(conn, tenant, stored.dataset, design, assessment, stored.id)
    result = _result(stored.id, stored.dataset, "approved", version, assessment)
    suggestions_repo.update(conn, tenant, stored.id, design=design, decision="approved", result=result,
                            version=version, approved_by=approved_by)
    return result


# -- internals --------------------------------------------------------------------------------------------

def _valid_design(columns: Sequence[Column]) -> Design:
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

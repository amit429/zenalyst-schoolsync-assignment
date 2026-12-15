"""Storage for suggestions and their latest check result.

Every query filters on tenant_id explicitly; row-level security (migrations/rls.py) is the second guard.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.rules.model import Column, Design
from app.tenants import Tenant


@dataclass(frozen=True)
class StoredSuggestion:
    id: uuid.UUID
    dataset: str
    design: Design
    decision: str
    result: dict[str, Any]
    version: int | None


def insert(conn: psycopg.Connection, tenant: Tenant, suggestion_id: uuid.UUID, dataset: str, design: Design,
           decision: str, result: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO suggestions (id, tenant_id, dataset, columns, decision, result) VALUES (%s, %s, %s, %s, %s, %s)",
        (suggestion_id, tenant.id, dataset, Jsonb([c.to_dict() for c in design]), decision, Jsonb(result)),
    )


def get(conn: psycopg.Connection, tenant: Tenant, suggestion_id: uuid.UUID) -> StoredSuggestion | None:
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            "SELECT id, dataset, columns, decision, result, version FROM suggestions WHERE tenant_id = %s AND id = %s",
            (tenant.id, suggestion_id),
        ).fetchone()
    if row is None:
        return None
    return StoredSuggestion(id=row["id"], dataset=row["dataset"],
                            design=tuple(Column.from_dict(c) for c in row["columns"]), decision=row["decision"],
                            result=row["result"], version=row["version"])


def update(conn: psycopg.Connection, tenant: Tenant, suggestion_id: uuid.UUID, *, design: Design, decision: str,
           result: dict[str, Any], version: int | None, approved_by: str | None = None) -> None:
    conn.execute(
        "UPDATE suggestions SET columns = %s, decision = %s, result = %s, version = %s, "
        "approved_by = COALESCE(%s, approved_by), updated_at = now() WHERE tenant_id = %s AND id = %s",
        (Jsonb([c.to_dict() for c in design]), decision, Jsonb(result), version, approved_by, tenant.id,
         suggestion_id),
    )

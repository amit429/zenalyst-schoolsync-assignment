"""Storage for immutable dataset versions (rows are only ever inserted; a trigger forbids changes)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.rules.model import Column, Design
from app.tenants import Tenant


@dataclass(frozen=True)
class SavedVersion:
    version: int
    design: Design
    design_hash: str
    change_type: str
    created_at: datetime

    def summary(self) -> dict:
        return {"version": self.version, "change_type": self.change_type, "created_at": self.created_at.isoformat()}

    def detail(self, dataset: str) -> dict:
        return {"dataset": dataset, "version": self.version, "change_type": self.change_type,
                "columns": [c.to_dict() for c in self.design], "created_at": self.created_at.isoformat()}


def latest(conn: psycopg.Connection, tenant: Tenant, dataset: str) -> SavedVersion | None:
    return _one(conn, "SELECT version, columns, design_hash, change_type, created_at FROM dataset_versions WHERE tenant_id = %s AND dataset = %s "
                      "ORDER BY version DESC LIMIT 1", (tenant.id, dataset))


def get(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int) -> SavedVersion | None:
    return _one(conn, "SELECT version, columns, design_hash, change_type, created_at FROM dataset_versions WHERE tenant_id = %s AND dataset = %s "
                      "AND version = %s", (tenant.id, dataset, version))


def list_versions(conn: psycopg.Connection, tenant: Tenant, dataset: str) -> list[SavedVersion]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute("SELECT version, columns, design_hash, change_type, created_at FROM dataset_versions WHERE tenant_id = %s AND dataset = %s "
                           "ORDER BY version", (tenant.id, dataset)).fetchall()
    return [_to_version(row) for row in rows]


def insert(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int, design: Design, design_hash: str,
           change_type: str, suggestion_id: uuid.UUID) -> SavedVersion:
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            "INSERT INTO dataset_versions (tenant_id, dataset, version, columns, design_hash, change_type, "
            "suggestion_id) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING version, columns, design_hash, change_type, created_at",
            (tenant.id, dataset, version, Jsonb([c.to_dict() for c in design]), design_hash, change_type,
             suggestion_id),
        ).fetchone()
    return _to_version(row)


def _one(conn: psycopg.Connection, query: str, params: tuple) -> SavedVersion | None:
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(query, params).fetchone()
    return _to_version(row) if row else None


def _to_version(row: dict) -> SavedVersion:
    return SavedVersion(version=row["version"], design=tuple(Column.from_dict(c) for c in row["columns"]),
                        design_hash=row["design_hash"], change_type=row["change_type"], created_at=row["created_at"])

"""Bonus storage: the active-version pointer, the stable views, and the activation safety queries."""
from __future__ import annotations

from dataclasses import dataclass

import psycopg
from psycopg import sql

from app.db.names import clean_table, stable_view, tenant_schema
from app.rules.activation import TotalComparison
from app.rules.model import NUMERIC_TYPES, Design
from app.tenants import Tenant


@dataclass(frozen=True)
class Active:
    version: int
    history: list[int]


def get_active(conn: psycopg.Connection, tenant: Tenant, dataset: str, *, for_update: bool = False) -> Active | None:
    query = "SELECT version, history FROM active_versions WHERE tenant_id = %s AND dataset = %s"
    row = conn.execute(query + (" FOR UPDATE" if for_update else ""), (tenant.id, dataset)).fetchone()
    return Active(row[0], list(row[1])) if row else None


def set_active(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int, history: list[int]) -> None:
    conn.execute("INSERT INTO active_versions (tenant_id, dataset, version, history) VALUES (%s, %s, %s, %s) "
                 "ON CONFLICT (tenant_id, dataset) DO UPDATE SET version = EXCLUDED.version, "
                 "history = EXCLUDED.history, updated_at = now()", (tenant.id, dataset, version, history))


def replace_view(conn: psycopg.Connection, tenant: Tenant, dataset: str, build_no: int, design: Design) -> None:
    """Point the stable view at a build. Call inside the switching transaction: DROP + CREATE become visible
    together at commit. (CREATE OR REPLACE can't change a column's type, e.g. marks bigint -> numeric.)
    Concurrent readers of the view wait for the commit, then read the new definition; they don't fail."""
    columns = [sql.Identifier("source_file"), sql.Identifier("source_row")]
    columns += [sql.Identifier(c.meaning.value) for c in design]
    conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(tenant_schema(tenant.id)))
    conn.execute(sql.SQL("DROP VIEW IF EXISTS {}").format(stable_view(tenant.id, dataset)))
    conn.execute(sql.SQL("CREATE VIEW {} AS SELECT {} FROM {}").format(
        stable_view(tenant.id, dataset), sql.SQL(", ").join(columns), clean_table(build_no)))


def lost_rows(conn: psycopg.Connection, active_build: int, new_build: int) -> int:
    """Rows the active build loaded that the new build doesn't (rows are identified by raw_id)."""
    return conn.execute(sql.SQL("SELECT count(*) FROM {} a WHERE NOT EXISTS (SELECT 1 FROM {} b WHERE b.raw_id = a.raw_id)")
                        .format(clean_table(active_build), clean_table(new_build))).fetchone()[0]


def compare_totals(conn: psycopg.Connection, active_build: int, active_design: Design, new_build: int,
                   new_design: Design) -> list[TotalComparison]:
    """Totals of every numeric meaning present in both versions, over the rows both loaded."""
    new_types = {c.meaning: c.type for c in new_design}
    meanings = [c.meaning.value for c in active_design
                if c.type in NUMERIC_TYPES and new_types.get(c.meaning) in NUMERIC_TYPES]
    if not meanings:
        return []
    sums = sql.SQL(", ").join(
        sql.SQL("sum(a.{m})::numeric, sum(b.{m})::numeric").format(m=sql.Identifier(m)) for m in meanings)
    row = conn.execute(sql.SQL("SELECT {} FROM {} a JOIN {} b USING (raw_id)").format(
        sums, clean_table(active_build), clean_table(new_build))).fetchone()
    return [TotalComparison(m, row[2 * i], row[2 * i + 1]) for i, m in enumerate(meanings)]

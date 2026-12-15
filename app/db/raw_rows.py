"""THE single place that reads raw_records.

raw_records belongs to the seed loader and can't carry row-level security (we must not change it, and
the loader and public tests write to it without a tenant set). So every read of raw data goes through
this module, and every function here takes the Tenant and filters on it. One place to audit.
"""
from __future__ import annotations

import psycopg
from psycopg import sql

from app.tenants import Tenant


def dataset_exists(conn: psycopg.Connection, tenant: Tenant, dataset: str) -> bool:
    """A dataset exists for a tenant when it has at least one raw row (openapi conventions)."""
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM raw_records WHERE tenant_id = %s AND dataset = %s)", (tenant.id, dataset)
    ).fetchone()
    return bool(row[0])


def rows_of(tenant: Tenant, dataset: str, alias: str = "r") -> sql.Composable:
    """`raw_records <alias> WHERE <tenant and dataset match>` for compiled (literal-only) queries.

    Uses the loader's index on (tenant_id, dataset, source_file, source_row)."""
    return sql.SQL("raw_records {a} WHERE {a}.tenant_id = {t} AND {a}.dataset = {d}").format(
        a=sql.Identifier(alias), t=sql.Literal(tenant.id), d=sql.Literal(dataset))

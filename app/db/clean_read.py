"""Keyset-paged reads of clean tables and rejected values (architecture decision D7).

Every page is an index seek on (source_file, source_row, raw_id), so page 250 costs what page 1 costs.
Rows are serialised to JSON by PostgreSQL (json_build_object): exact numerics, dates as YYYY-MM-DD,
real booleans and nulls, fields named by meaning in design order. Python passes the text through
untouched, so a decimal never becomes a float.
"""
from __future__ import annotations

import psycopg
from psycopg import sql

from app.db.build_sql import clean_table
from app.rules.cursors import Cursor
from app.rules.model import Design
from app.tenants import Tenant


def rows_page(conn: psycopg.Connection, build_no: int, design: Design, after: Cursor | None,
              limit: int) -> list[tuple[str, str, int, int]]:
    """Up to `limit` rows after `after`, as (row_json_text, source_file, source_row, raw_id)."""
    fields = [sql.SQL("'source_file', source_file"), sql.SQL("'source_row', source_row")]
    fields += [sql.SQL("{}, {}").format(sql.Literal(c.meaning.value), sql.Identifier(c.meaning.value)) for c in design]
    where, params = sql.SQL(""), []
    if after is not None:
        where = sql.SQL("WHERE (source_file, source_row, raw_id) > (%s, %s, %s)")
        params = [after.source_file, after.source_row, after.raw_id]
    query = sql.SQL("SELECT json_build_object({fields})::text, source_file, source_row, raw_id FROM {table} {where} "
                    "ORDER BY source_file, source_row, raw_id LIMIT %s").format(
        fields=sql.SQL(", ").join(fields), table=clean_table(build_no), where=where)
    return conn.execute(query, (*params, limit)).fetchall()


def rejected_page(conn: psycopg.Connection, tenant: Tenant, build_no: int, after: Cursor | None,
                  limit: int) -> list[tuple]:
    """Up to `limit` rejected values after `after`: (source_file, source_row, raw_id, column, value, reason).

    Ordered by source_file, source_row, column (raw_id only breaks ties between repeated row numbers).
    A duplicate_id entry has no column; it never shares a raw row with other entries, so '' sorts it safely."""
    where, params = sql.SQL(""), []
    if after is not None:
        where = sql.SQL("AND (source_file, source_row, raw_id, COALESCE(column_name, '')) > (%s, %s, %s, %s)")
        params = [after.source_file, after.source_row, after.raw_id, after.column or ""]
    query = sql.SQL("SELECT source_file, source_row, raw_id, column_name, value, reason FROM rejected_values "
                    "WHERE tenant_id = %s AND build_no = %s {where} "
                    "ORDER BY source_file, source_row, raw_id, COALESCE(column_name, '') LIMIT %s").format(where=where)
    return conn.execute(query, (tenant.id, build_no, *params, limit)).fetchall()

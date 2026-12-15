"""Measure every check for a suggested design in one set-based query over the dataset's raw rows.

Shape of the query (built per design, all values as literals, see cast_sql):

    WITH base AS MATERIALIZED (            -- one pass over raw_records
        SELECT source_file, source_row,
               row_data ? 'Marks'                AS p0,     -- key present?
               btrim(row_data ->> 'Marks', ws)   AS v0,     -- trimmed value, computed once
               ...
        FROM raw_records WHERE tenant_id = ... AND dataset = ...
    ),
    flags AS MATERIALIZED (                -- one boolean per (column, check) per row
        SELECT source_file, source_row, p0,
               <empty(v0)>                        AS e0,
               NOT e0 AND NOT <valid(v0)>         AS f0,     -- type_cast failure
               NOT e0 AND <leading zero(v0)>      AS z0,
               NOT e0 AND <valid(v0)>             AS ac0,    -- counted by date_ambiguous
               ... AND <ambiguous(v0)>            AS a0,
               (e_i OR e_j)                       AS id_empty,
               NOT id_empty AND row_number() OVER (PARTITION BY v_i, v_j
                                ORDER BY source_file, source_row) > 1 AS id_dup
        FROM base
    )
    SELECT count(*), bool_or(p0), count(*) FILTER (WHERE e0), ...,
           (SELECT jsonb_agg(...) FROM (SELECT ... FROM flags WHERE f0
                                        ORDER BY source_file, source_row LIMIT 10) s)   -- samples
    FROM flags

Only counts and at most 10 sample rows per check leave the database; Python (rules/checks.py) decides.
"""
from __future__ import annotations

from collections.abc import Sequence

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.db import cast_sql
from app.db.raw_rows import rows_of
from app.rules.casting import SWAPPED_FORMAT
from app.rules.checks import SAMPLE_LIMIT, CheckStats, ColumnStats, TableStats
from app.rules.model import NUMERIC_TYPES, Column, ColumnType
from app.tenants import Tenant


def run_checks(conn: psycopg.Connection, tenant: Tenant, dataset: str, design: Sequence[Column]) -> CheckStats:
    query = _checks_query(tenant, dataset, design)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(query)  # literal-only query: no parameters (see cast_sql.run_compiled)
        row = cur.fetchone()
    return _to_stats(row, design)


def _checks_query(tenant: Tenant, dataset: str, design: Sequence[Column]) -> sql.Composable:
    ident = sql.Identifier
    base_items = [sql.SQL("r.source_file"), sql.SQL("r.source_row")]
    flag_items = [sql.SQL("source_file"), sql.SQL("source_row")]
    totals = [sql.SQL("count(*) AS rows")]
    samples: list[tuple[str, sql.Composable]] = []  # (output alias, failing-row condition)

    for i, column in enumerate(design):
        p, v, e = ident(f"p{i}"), ident(f"v{i}"), ident(f"e{i}")
        base_items += [
            sql.SQL("{} AS {}").format(cast_sql.key_present(column, sql.SQL("r.row_data")), p),
            sql.SQL("{} AS {}").format(cast_sql.trimmed_value(cast_sql.raw_value(column, sql.SQL("r.row_data"))), v),
        ]
        empty = cast_sql.is_empty(v, column)
        valid = cast_sql.is_valid(v, column)
        flag_items += [p, sql.SQL("{} AS {}").format(empty, e)]
        totals += [sql.SQL("COALESCE(bool_or({}), false) AS {}").format(p, ident(f"c{i}_present")),
                   sql.SQL("count(*) FILTER (WHERE {}) AS {}").format(e, ident(f"c{i}_empty"))]
        samples.append((f"c{i}_s_not_empty", e))

        if column.type is not ColumnType.TEXT:
            f = ident(f"f{i}")
            flag_items.append(sql.SQL("(NOT {} AND NOT {}) AS {}").format(empty, valid, f))
            totals.append(sql.SQL("count(*) FILTER (WHERE {}) AS {}").format(f, ident(f"c{i}_cast_failed")))
            samples.append((f"c{i}_s_type_cast", f))
        if column.type in NUMERIC_TYPES:
            z = ident(f"z{i}")
            flag_items.append(sql.SQL("(NOT {} AND {}) AS {}").format(empty, cast_sql.has_leading_zero(v), z))
            totals.append(sql.SQL("count(*) FILTER (WHERE {}) AS {}").format(z, ident(f"c{i}_leading_zero")))
            samples.append((f"c{i}_s_leading_zeros", z))
        if column.type is ColumnType.DATE and column.format in SWAPPED_FORMAT:
            ac, a = ident(f"ac{i}"), ident(f"a{i}")
            flag_items += [sql.SQL("(NOT {} AND {}) AS {}").format(empty, valid, ac),
                           sql.SQL("(NOT {} AND {}) AS {}").format(empty, cast_sql.is_ambiguous(v, column), a)]
            totals += [sql.SQL("count(*) FILTER (WHERE {}) AS {}").format(ac, ident(f"c{i}_ambiguous_checked")),
                       sql.SQL("count(*) FILTER (WHERE {}) AS {}").format(a, ident(f"c{i}_ambiguous"))]
            samples.append((f"c{i}_s_date_ambiguous", a))

    id_positions = [i for i, column in enumerate(design) if column.part_of_id]
    if id_positions:
        any_empty = sql.SQL(" OR ").join(cast_sql.is_empty(ident(f"v{i}"), design[i]) for i in id_positions)
        id_values = sql.SQL(", ").join(ident(f"v{i}") for i in id_positions)
        flag_items += [
            sql.SQL("({}) AS id_empty").format(any_empty),
            # Rows with an empty ID part are left out of uniqueness (id_not_empty counts them).
            sql.SQL("(NOT ({e}) AND row_number() OVER (PARTITION BY {ids} ORDER BY source_file, source_row) > 1) "
                    "AS id_dup").format(e=any_empty, ids=id_values),
        ]
        totals += [sql.SQL("count(*) FILTER (WHERE id_empty) AS id_empty"),
                   sql.SQL("count(*) FILTER (WHERE NOT id_empty) AS id_full"),
                   sql.SQL("count(*) FILTER (WHERE id_dup) AS id_duplicates")]
        samples += [("t_s_id_not_empty", sql.SQL("id_empty")), ("t_s_id_unique", sql.SQL("id_dup"))]

    sample_items = [
        sql.SQL("(SELECT COALESCE(jsonb_agg(jsonb_build_object('source_file', s.source_file, 'source_row', "
                "s.source_row) ORDER BY s.source_file, s.source_row), '[]'::jsonb) FROM (SELECT source_file, "
                "source_row FROM flags WHERE {cond} ORDER BY source_file, source_row LIMIT {limit}) s) AS {alias}"
                ).format(cond=cond, limit=sql.Literal(SAMPLE_LIMIT), alias=ident(alias))
        for alias, cond in samples
    ]
    return sql.SQL(
        "WITH base AS MATERIALIZED (SELECT {base} FROM {raw}), "
        "flags AS MATERIALIZED (SELECT {flags} FROM base) "
        "SELECT {totals} FROM flags"
    ).format(base=sql.SQL(", ").join(base_items), raw=rows_of(tenant, dataset),
             flags=sql.SQL(", ").join(flag_items), totals=sql.SQL(", ").join(totals + sample_items))


def _to_stats(row: dict, design: Sequence[Column]) -> CheckStats:
    rows = row["rows"]
    columns = []
    for i, _ in enumerate(design):
        prefix = f"c{i}_s_"
        samples = {key[len(prefix):]: value for key, value in row.items() if key.startswith(prefix)}
        empty = row[f"c{i}_empty"]
        columns.append(ColumnStats(
            present=row[f"c{i}_present"], empty=empty, nonempty=rows - empty,
            cast_failed=row.get(f"c{i}_cast_failed", 0), leading_zero=row.get(f"c{i}_leading_zero", 0),
            ambiguous_checked=row.get(f"c{i}_ambiguous_checked", 0), ambiguous=row.get(f"c{i}_ambiguous", 0),
            samples=samples,
        ))
    table_samples = {key[len("t_s_"):]: value for key, value in row.items() if key.startswith("t_s_")}
    table = TableStats(id_empty=row.get("id_empty", 0), id_full=row.get("id_full", 0),
                       id_duplicates=row.get("id_duplicates", 0), samples=table_samples)
    return CheckStats(rows=rows, columns=tuple(columns), table=table)

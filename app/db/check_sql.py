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
from dataclasses import dataclass, field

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


@dataclass
class _QueryParts:
    """The pieces of the check query, collected column by column."""
    base: list[sql.Composable] = field(default_factory=lambda: [sql.SQL("r.source_file"), sql.SQL("r.source_row")])
    flags: list[sql.Composable] = field(default_factory=lambda: [sql.SQL("source_file"), sql.SQL("source_row")])
    totals: list[sql.Composable] = field(default_factory=lambda: [sql.SQL("count(*) AS rows")])
    samples: list[tuple[str, sql.Composable]] = field(default_factory=list)  # (output alias, failing-row flag)

    def measure(self, flag: str, condition: sql.Composable, total: str, sample: str | None = None) -> None:
        """One check measurement: a per-row boolean `flag`, how many rows have it (`total`), and optionally
        up to SAMPLE_LIMIT of those rows (`sample`)."""
        self.flags.append(sql.SQL("{} AS {}").format(condition, sql.Identifier(flag)))
        self.totals.append(sql.SQL("count(*) FILTER (WHERE {}) AS {}").format(sql.Identifier(flag),
                                                                               sql.Identifier(total)))
        if sample:
            self.samples.append((sample, sql.Identifier(flag)))


def _checks_query(tenant: Tenant, dataset: str, design: Sequence[Column]) -> sql.Composable:
    parts = _QueryParts()
    for i, column in enumerate(design):
        _measure_column(parts, i, column)
    _measure_id(parts, design)
    samples = [
        sql.SQL("(SELECT COALESCE(jsonb_agg(jsonb_build_object('source_file', s.source_file, 'source_row', "
                "s.source_row) ORDER BY s.source_file, s.source_row), '[]'::jsonb) FROM (SELECT source_file, "
                "source_row FROM flags WHERE {flag} ORDER BY source_file, source_row LIMIT {limit}) s) AS {alias}"
                ).format(flag=flag, limit=sql.Literal(SAMPLE_LIMIT), alias=sql.Identifier(alias))
        for alias, flag in parts.samples
    ]
    return sql.SQL(
        "WITH base AS MATERIALIZED (SELECT {base} FROM {raw}), "
        "flags AS MATERIALIZED (SELECT {flags} FROM base) "
        "SELECT {totals} FROM flags"
    ).format(base=sql.SQL(", ").join(parts.base), raw=rows_of(tenant, dataset),
             flags=sql.SQL(", ").join(parts.flags), totals=sql.SQL(", ").join(parts.totals + samples))


def _measure_column(parts: _QueryParts, i: int, column: Column) -> None:
    """The column checks for design column `i`: present, empty, type_cast, leading_zeros, date_ambiguous."""
    row = sql.SQL("r.row_data")
    present, v = sql.Identifier(f"p{i}"), sql.Identifier(f"v{i}")
    # base computes the trimmed value once; every check below reuses it.
    parts.base += [sql.SQL("{} AS {}").format(cast_sql.key_present(column, row), present),
                   sql.SQL("{} AS {}").format(cast_sql.trimmed_value(cast_sql.raw_value(column, row)), v)]
    parts.flags.append(present)
    parts.totals.append(sql.SQL("COALESCE(bool_or({}), false) AS {}").format(present,
                                                                            sql.Identifier(f"c{i}_present")))
    empty, valid = cast_sql.is_empty(v, column), cast_sql.is_valid(v, column)
    parts.measure(f"e{i}", empty, f"c{i}_empty", f"c{i}_s_not_empty")
    if column.type is not ColumnType.TEXT:
        parts.measure(f"f{i}", sql.SQL("(NOT {} AND NOT {})").format(empty, valid), f"c{i}_cast_failed",
                      f"c{i}_s_type_cast")
    if column.type in NUMERIC_TYPES:
        parts.measure(f"z{i}", sql.SQL("(NOT {} AND {})").format(empty, cast_sql.has_leading_zero(v)),
                      f"c{i}_leading_zero", f"c{i}_s_leading_zeros")
    if column.type is ColumnType.DATE and column.format in SWAPPED_FORMAT:
        parts.measure(f"ac{i}", sql.SQL("(NOT {} AND {})").format(empty, valid), f"c{i}_ambiguous_checked")
        parts.measure(f"a{i}", sql.SQL("(NOT {} AND {})").format(empty, cast_sql.is_ambiguous(v, column)),
                      f"c{i}_ambiguous", f"c{i}_s_date_ambiguous")


def _measure_id(parts: _QueryParts, design: Sequence[Column]) -> None:
    """The table checks on the ID columns: id_not_empty and id_unique (repeat of an EARLIER row's ID)."""
    positions = [i for i, column in enumerate(design) if column.part_of_id]
    if not positions:
        return
    any_empty = sql.SQL("({})").format(
        sql.SQL(" OR ").join(cast_sql.is_empty(sql.Identifier(f"v{i}"), design[i]) for i in positions))
    id_values = sql.SQL(", ").join(sql.Identifier(f"v{i}") for i in positions)
    parts.measure("id_empty", any_empty, "id_empty", "t_s_id_not_empty")
    parts.totals.append(sql.SQL("count(*) FILTER (WHERE NOT id_empty) AS id_full"))
    # Rows with an empty ID part are left out of uniqueness (id_not_empty counts them).
    repeat = sql.SQL("(NOT {e} AND row_number() OVER (PARTITION BY {ids} ORDER BY source_file, source_row) > 1)"
                     ).format(e=any_empty, ids=id_values)
    parts.measure("id_dup", repeat, "id_duplicates", "t_s_id_unique")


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

"""Build a typed clean table from raw rows, set-based (architecture decisions D4 and D6).

The caller (services/builds.run_build) runs build_clean_table() inside ONE REPEATABLE READ transaction,
so every statement sees the same snapshot of raw_records and nothing is visible until commit:

    1. CREATE TABLE clean.b_<n>        typed columns named by meaning (never by client text)
    2. CREATE TEMP TABLE build_stage   one pass over the raw rows: raw value, trimmed value, empty flag and
                                       rejection reason per column, row_ok, and each good row's rank within
                                       its ID (lowest source_file, source_row first)
    3. INSERT rejected_values          one row per bad value (cannot_convert / empty_not_allowed)
    4. INSERT INTO clean.b_<n>         good rows ranked first for their ID, values cast with the SAME compiled
                                       expressions the checks used (db/cast_sql.py)
    5. INSERT rejected_values          duplicate_id for good rows that lost their ID to an earlier row
    6. verify rows_received = rows_loaded + rows_rejected, add the primary key, ANALYZE
    7. move the version's pointer to this build (forward only) and mark the job succeeded

If anything fails, the transaction rolls back, including CREATE TABLE: no half-built table ever exists.

Statements built from compiled expressions are literal-only (see cast_sql.run_compiled).
"""
from __future__ import annotations

from dataclasses import dataclass

import psycopg
from psycopg import sql

from app.db import cast_sql, jobs_repo
from app.db.jobs_repo import Job
from app.db.raw_rows import rows_of
from app.rules.model import Design
from app.tenants import Tenant


class BuildError(Exception):
    """A build that cannot complete correctly. Its message is safe to show to the caller."""


@dataclass(frozen=True)
class BuildCounts:
    received: int
    loaded: int
    rejected: int


def clean_table(build_no: int) -> sql.Composable:
    """clean.b_<n>: our own name, built from an integer, never from client data."""
    return sql.Identifier("clean", f"b_{int(build_no)}")


def build_clean_table(conn: psycopg.Connection, job: Job, design: Design) -> BuildCounts:
    table = clean_table(job.build_no)
    cast_sql.run_compiled(conn, _create_table(table, design))
    cast_sql.run_compiled(conn, _stage(job, design))
    cast_sql.run_compiled(conn, _insert_value_rejections(job, design))
    loaded = cast_sql.run_compiled(conn, _insert_clean_rows(table, design)).rowcount
    cast_sql.run_compiled(conn, _insert_duplicate_rejections(job))

    received = conn.execute("SELECT count(*) FROM build_stage").fetchone()[0]
    rejected_rows = conn.execute(
        "SELECT count(DISTINCT raw_id) FROM rejected_values WHERE build_no = %s", (job.build_no,)).fetchone()[0]
    if received != loaded + rejected_rows:
        # Can't happen by construction; refusing to publish beats publishing a table that loses rows.
        raise BuildError(f"Row accounting failed: received {received}, loaded {loaded}, rejected {rejected_rows}.")

    _finish_table(conn, table)
    point_version_at(conn, job)
    jobs_repo.mark_succeeded(conn, job.job_id, received, loaded, rejected_rows)
    return BuildCounts(received, loaded, rejected_rows)


def point_version_at(conn: psycopg.Connection, job: Job) -> None:
    """Make this build the one readers of the version use, unless a newer build already is (forward only)."""
    row = conn.execute("SELECT build_no FROM version_builds WHERE tenant_id = %s AND dataset = %s AND version = %s "
                       "FOR UPDATE", (job.tenant_id, job.dataset, job.version)).fetchone()
    if row is None:
        conn.execute("INSERT INTO version_builds (tenant_id, dataset, version, build_no) VALUES (%s, %s, %s, %s)",
                     (job.tenant_id, job.dataset, job.version, job.build_no))
    elif row[0] < job.build_no:
        conn.execute("UPDATE version_builds SET build_no = %s, updated_at = now() "
                     "WHERE tenant_id = %s AND dataset = %s AND version = %s",
                     (job.build_no, job.tenant_id, job.dataset, job.version))
        jobs_repo.mark_superseded(conn, row[0])
    else:
        jobs_repo.mark_superseded(conn, job.build_no)  # a newer build already won; ours is cleaned up later


# -- per-version build lock (session level) -------------------------------------------------------------

def _version_lock_key(job: Job) -> str:
    return f"build/{job.tenant_id}/{job.dataset}/{job.version}"


def lock_version_build(conn: psycopg.Connection, job: Job) -> None:
    """Session-level, taken BEFORE the build transaction starts: builds of one version run one at a time, and
    each starts its snapshot after the previous one committed (so the pointer row never conflicts). It also
    marks the job as alive for crash recovery in other processes."""
    conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (_version_lock_key(job),))


def try_lock_version_build(conn: psycopg.Connection, job: Job) -> bool:
    return conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))",
                        (_version_lock_key(job),)).fetchone()[0]


def unlock_version_build(conn: psycopg.Connection, job: Job) -> None:
    conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (_version_lock_key(job),))


def drop_build(conn: psycopg.Connection, tenant: Tenant, build_no: int) -> None:
    """Cleanup of a superseded build: its table and its rejected values."""
    conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(clean_table(build_no)))
    conn.execute("DELETE FROM rejected_values WHERE tenant_id = %s AND build_no = %s", (tenant.id, build_no))


# -- SQL pieces -----------------------------------------------------------------------------------------------

def _create_table(table: sql.Composable, design: Design) -> sql.Composable:
    columns = [sql.SQL("source_file text NOT NULL"), sql.SQL("source_row integer NOT NULL"),
               sql.SQL("raw_id bigint NOT NULL")]  # raw_id: tiebreak, files may repeat a row number
    columns += [sql.SQL("{} {}").format(sql.Identifier(c.meaning.value), sql.SQL(cast_sql.PG_TYPES[c.type]))
                for c in design]
    return sql.SQL("CREATE TABLE {} ({})").format(table, sql.SQL(", ").join(columns))


def _stage(job: Job, design: Design) -> sql.Composable:
    """build_stage: everything later statements need, computed in one pass over raw_records."""
    ident = sql.Identifier
    base = [sql.SQL("r.source_file"), sql.SQL("r.source_row"), sql.SQL("r.id AS raw_id")]
    flagged = [sql.SQL("b.*")]
    for i, column in enumerate(design):
        raw = cast_sql.raw_value(column, sql.SQL("r.row_data"))
        base += [sql.SQL("{} AS {}").format(raw, ident(f"r{i}")),
                 sql.SQL("{} AS {}").format(cast_sql.trimmed_value(raw), ident(f"v{i}"))]
        v = sql.SQL("b.{}").format(ident(f"v{i}"))
        empty = cast_sql.is_empty(v, column)
        required = not column.can_be_empty or column.part_of_id
        reason = sql.SQL("CASE WHEN {empty} THEN {if_empty} WHEN NOT {valid} THEN 'cannot_convert' END").format(
            empty=empty, valid=cast_sql.is_valid(v, column),
            if_empty=sql.SQL("'empty_not_allowed'" if required else "NULL"))
        flagged += [sql.SQL("{} AS {}").format(empty, ident(f"e{i}")),
                    sql.SQL("{}::text AS {}").format(reason, ident(f"bad{i}"))]

    row_ok = sql.SQL(" AND ").join(sql.SQL("f.{} IS NULL").format(ident(f"bad{i}")) for i in range(len(design)))
    id_values = [sql.SQL("o.{}").format(ident(f"v{i}")) for i, c in enumerate(design) if c.part_of_id]
    # Rank among GOOD rows sharing an ID, lowest source_file/source_row first (same trimmed-text comparison
    # as the id_unique check). Without ID columns nothing can repeat: every good row ranks 1.
    rank = (sql.SQL("CASE WHEN o.row_ok THEN row_number() OVER (PARTITION BY o.row_ok, {} "
                    "ORDER BY o.source_file, o.source_row, o.raw_id) END").format(sql.SQL(", ").join(id_values))
            if id_values else sql.SQL("CASE WHEN o.row_ok THEN 1 END"))
    return sql.SQL(
        "CREATE TEMP TABLE build_stage ON COMMIT DROP AS "
        "SELECT o.*, {rank} AS id_rank FROM ("
        "  SELECT f.*, ({row_ok}) AS row_ok FROM ("
        "    SELECT {flagged} FROM (SELECT {base} FROM {raw}) b"
        "  ) f"
        ") o"
    ).format(rank=rank, row_ok=row_ok, flagged=sql.SQL(", ").join(flagged),
             base=sql.SQL(", ").join(base), raw=rows_of(Tenant(job.tenant_id), job.dataset))


def _insert_value_rejections(job: Job, design: Design) -> sql.Composable:
    values = sql.SQL(", ").join(
        sql.SQL("({}, s.{}, s.{})").format(sql.Literal(c.source_name), sql.Identifier(f"r{i}"),
                                          sql.Identifier(f"bad{i}"))
        for i, c in enumerate(design))
    return sql.SQL(
        "INSERT INTO rejected_values (tenant_id, build_no, source_file, source_row, raw_id, column_name, value, reason) "
        "SELECT {t}, {n}, s.source_file, s.source_row, s.raw_id, x.col, x.val, x.reason "
        "FROM build_stage s CROSS JOIN LATERAL (VALUES {values}) AS x(col, val, reason) "
        "WHERE NOT s.row_ok AND x.reason IS NOT NULL"
    ).format(t=sql.Literal(job.tenant_id), n=sql.Literal(job.build_no), values=values)


def _insert_clean_rows(table: sql.Composable, design: Design) -> sql.Composable:
    targets = [sql.SQL("source_file"), sql.SQL("source_row"), sql.SQL("raw_id")]
    values = [sql.SQL("s.source_file"), sql.SQL("s.source_row"), sql.SQL("s.raw_id")]
    for i, column in enumerate(design):
        v = sql.SQL("s.{}").format(sql.Identifier(f"v{i}"))
        targets.append(sql.Identifier(column.meaning.value))
        # Empty values (including empty_values like 'AB') load as NULL, whatever the type.
        values.append(sql.SQL("CASE WHEN s.{} THEN NULL ELSE {} END").format(
            sql.Identifier(f"e{i}"), cast_sql.typed_value(v, column)))
    return sql.SQL("INSERT INTO {} ({}) SELECT {} FROM build_stage s WHERE s.row_ok AND s.id_rank = 1").format(
        table, sql.SQL(", ").join(targets), sql.SQL(", ").join(values))


def _insert_duplicate_rejections(job: Job) -> sql.Composable:
    return sql.SQL(
        "INSERT INTO rejected_values (tenant_id, build_no, source_file, source_row, raw_id, column_name, value, reason) "
        "SELECT {t}, {n}, s.source_file, s.source_row, s.raw_id, NULL, NULL, 'duplicate_id' "
        "FROM build_stage s WHERE s.row_ok AND s.id_rank > 1"
    ).format(t=sql.Literal(job.tenant_id), n=sql.Literal(job.build_no))


def _finish_table(conn: psycopg.Connection, table: sql.Composable) -> None:
    """Index after loading (much faster than maintaining it row by row), then refresh planner statistics."""
    conn.execute(sql.SQL("ALTER TABLE {} ADD PRIMARY KEY (source_file, source_row, raw_id)").format(table))
    conn.execute(sql.SQL("ANALYZE {}").format(table))

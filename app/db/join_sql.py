"""Measure a join between two clean tables in one statement.

Column names are meanings (a fixed list), still quoted as identifiers; tables are clean.b_<n>. Empty
values are NULL in clean tables, so `k IS NOT NULL` is "non-empty" and NULLs never match.
"""
from __future__ import annotations

import psycopg
from psycopg import sql

from app.db.build_sql import clean_table
from app.rules.joins import JoinStats


def join_stats(conn: psycopg.Connection, left_build: int, left_column: str, right_build: int,
               right_column: str) -> JoinStats:
    query = sql.SQL("""
        WITH l AS (SELECT {lc} AS k FROM {lt}),
             r AS (SELECT {rc} AS k FROM {rt}),
             lc AS (SELECT k, count(*) AS n FROM l WHERE k IS NOT NULL GROUP BY k),
             rc AS (SELECT k, count(*) AS n FROM r WHERE k IS NOT NULL GROUP BY k)
        SELECT (SELECT count(*) FROM l),
               (SELECT count(*) FROM r),
               COALESCE((SELECT sum(n) FROM lc), 0),
               COALESCE((SELECT sum(lc.n) FROM lc JOIN rc USING (k)), 0),
               NOT EXISTS (SELECT 1 FROM lc WHERE n > 1),
               NOT EXISTS (SELECT 1 FROM rc WHERE n > 1),
               EXISTS (SELECT 1 FROM lc JOIN rc USING (k) WHERE rc.n > 1)
    """).format(lc=sql.Identifier(left_column), lt=clean_table(left_build),
                rc=sql.Identifier(right_column), rt=clean_table(right_build))
    left_rows, right_rows, nonempty, matched, left_unique, right_unique, double = conn.execute(query).fetchone()
    return JoinStats(left_rows, right_rows, int(nonempty), int(matched), left_unique, right_unique, double)

"""Python and SQL must agree on every casting decision (architecture decision D1).

Each tricky value is evaluated by the pure Python rules (app/rules/casting.py) and by the SQL that
db/cast_sql.py compiles from the same rules, and the answers are compared one by one.
"""
import json

import pytest
from psycopg import sql

from app.db import cast_sql
from app.rules import casting
from app.rules.model import Column, ColumnType, Meaning

MISSING = object()  # the key is absent from the row
TRICKY = [
    MISSING, "", "   ", "\t\n", "0078", "-12", "+5", " 78 ", "\t78\n", "78.5", ".5", "5.", ".", "1,000", "1_000",
    "AB", " AB ", "ab", "YES", "t", "Y", "maybe", "0", "00", "07.5", "0.5", "-007", "1e3", "NaN", "Infinity",
    "४", "١٢", "9223372036854775807", "9223372036854775808", "-9223372036854775808", "-9223372036854775809",
    "31/02/2026", "29/02/2024", "29/02/2026", "15/06/2026", "06/07/2026", "12/12/2026", "13/06/2026", "06/13/2026",
    "2026-06-29", "2026-6-29", "2026-02-30", "01/01/0000", "0000-01-01", "15-06-2026", "06-15-2026", "06-07-2026",
    "05-Jul-2026", "05-jul-2026", "05-JUL-2026", "05-Jux-2026", "31-Feb-2026", "5/6/2026",
]
COLUMNS = (
    [Column("V", Meaning.OTHER, t, True, False, empty_values=("AB",)) for t in
     (ColumnType.TEXT, ColumnType.INTEGER, ColumnType.DECIMAL, ColumnType.BOOLEAN)]
    + [Column("V", Meaning.OTHER, ColumnType.DATE, True, False, format=f) for f in casting.DATE_FORMATS]
)


def sql_answers(conn, column: Column) -> list[tuple]:
    """Evaluate every compiled expression for every TRICKY value in one query."""
    row = sql.SQL("r.row_data")
    v = cast_sql.trimmed_value(cast_sql.raw_value(column, row))
    query = sql.SQL(
        "SELECT {empty}, CASE WHEN NOT {empty} THEN {valid} END, CASE WHEN NOT {empty} THEN {zero} END, "
        "CASE WHEN NOT {empty} THEN {ambiguous} END, CASE WHEN NOT {empty} THEN {typed} END "
        "FROM jsonb_array_elements({rows}::jsonb) WITH ORDINALITY AS r(row_data, n) ORDER BY n"
    ).format(empty=cast_sql.is_empty(v, column), valid=cast_sql.is_valid(v, column),
             zero=cast_sql.has_leading_zero(v), ambiguous=cast_sql.is_ambiguous(v, column),
             typed=cast_sql.typed_value(v, column),
             rows=sql.Literal(json.dumps([{} if value is MISSING else {"V": value} for value in TRICKY])))
    return cast_sql.run_compiled(conn, query).fetchall()


def python_answer(value, column: Column) -> tuple:
    raw = None if value is MISSING else value
    if casting.is_empty(raw, column.empty_values):
        return (True, None, None, None, None)
    v = casting.trim(raw)
    valid = casting.is_valid(v, column)
    ambiguous = column.type is ColumnType.DATE and casting.is_ambiguous(v, column.format)
    return (False, valid, casting.has_leading_zero(v), ambiguous, casting.convert(v, column) if valid else None)


@pytest.mark.parametrize("column", COLUMNS, ids=lambda c: f"{c.type.value}-{c.format or ''}")
def test_python_and_sql_agree(pool, column):
    with pool.connection() as conn:
        answers = sql_answers(conn, column)
    for value, sql_answer in zip(TRICKY, answers):
        expected = python_answer(value, column)
        assert tuple(sql_answer) == expected, f"value {value!r}: python {expected} vs sql {tuple(sql_answer)}"


HOSTILE_NAMES = ["marks; DROP TABLE raw_records", 'a"b', "'); DELETE FROM raw_records; --", "x" * 200,
                 "अंक", "row_data", "\\", "%s", "{}", "Present?"]


@pytest.mark.parametrize("name", HOSTILE_NAMES)
def test_hostile_source_names_are_only_json_keys(pool, name):
    column = Column(name, Meaning.OTHER, ColumnType.INTEGER, True, False)
    with pool.connection() as conn:
        before = conn.execute("SELECT count(*) FROM raw_records").fetchone()[0]
        expr = cast_sql.typed_value(cast_sql.trimmed_value(cast_sql.raw_value(column, sql.SQL("r.row_data"))), column)
        doc = sql.Literal(json.dumps({name: " 0042 "}))
        query = sql.SQL("SELECT {} FROM (SELECT {}::jsonb AS row_data) r").format(expr, doc)
        value = cast_sql.run_compiled(conn, query).fetchone()[0]
        assert value == 42
        assert conn.execute("SELECT count(*) FROM raw_records").fetchone()[0] == before


def test_compiled_queries_refuse_parameters(pool):
    # Client strings are embedded as escaped literals; with parameters, psycopg would read a '%s' inside one
    # as a placeholder. run_compiled makes "no parameters" impossible to forget.
    with pool.connection() as conn, pytest.raises(TypeError):
        cast_sql.run_compiled(conn, sql.SQL("SELECT 1"), ("x",))

"""Compile the casting rules in app/rules/casting.py into SQL expressions.

Nothing here decides what a rule is; it only translates the data defined in casting.py, so checks and
builds (which both use these expressions) agree with the Python rules. tests/db/test_cast_parity.py
proves it value by value.

Safety: a column's source_name comes from the school's file. It is only ever embedded as a string
*literal* (the JSON key in `row_data ->> '<name>'`), never as an identifier, so a column called
`marks; DROP TABLE raw_records` is just a key that holds a value.

IMPORTANT: client strings (source names, empty_values) are embedded with sql.Literal, which escapes them
properly. psycopg treats '%' in query text as a parameter marker whenever a query is executed WITH
parameters, even inside a literal, so a column named '%s' would break such a query. Queries that embed
these expressions are therefore always executed WITHOUT parameters, through run_compiled(). Every other
value in them (tenant, dataset) is a Literal too.

Expressions take `v`, an SQL expression for the column's trimmed value, so queries can compute the
trimmed value once (in a subquery) and reuse it in every predicate.
"""
from __future__ import annotations

import psycopg
from psycopg import sql

from app.rules import casting
from app.rules.model import Column, ColumnType

PG_TYPES: dict[ColumnType, str] = {
    ColumnType.TEXT: "text",
    ColumnType.INTEGER: "bigint",
    ColumnType.DECIMAL: "numeric",   # exact: totals never drift (the bonus activation check compares sums)
    ColumnType.DATE: "date",
    ColumnType.BOOLEAN: "boolean",
}


def run_compiled(conn: psycopg.Connection, query: sql.Composable, *must_be_empty) -> psycopg.Cursor:
    """Execute a query containing compiled expressions. It takes no parameters by design (see above)."""
    if must_be_empty:
        raise TypeError("compiled queries embed their values as literals; pass no parameters")
    return conn.execute(query)


def raw_value(column: Column, row: sql.Composable) -> sql.Composable:
    """The value as received (NULL if the key is missing)."""
    return sql.SQL("({} ->> {})").format(row, sql.Literal(column.source_name))


def key_present(column: Column, row: sql.Composable) -> sql.Composable:
    """True if the row has this column at all (the column_exists check)."""
    return sql.SQL("({} ? {})").format(row, sql.Literal(column.source_name))


def trimmed_value(raw: sql.Composable) -> sql.Composable:
    return sql.SQL("btrim({}, {})").format(raw, sql.Literal(casting.WHITESPACE))


def is_empty(v: sql.Composable, column: Column) -> sql.Composable:
    return sql.SQL("({v} IS NULL OR {v} = '' OR {v} = ANY({empty}))").format(
        v=v, empty=_text_array(column.empty_values))


def is_valid(v: sql.Composable, column: Column) -> sql.Composable:
    """For a non-empty trimmed value: does it convert to the column's type?"""
    if column.type is ColumnType.TEXT:
        return sql.SQL("true")
    if column.type is ColumnType.INTEGER:
        # The regex is the spec's rule; pg_input_is_valid adds bigint's range (it also accepts things the
        # regex forbids, like '1_000', so both must hold).
        return sql.SQL("({v} ~ {re} AND pg_input_is_valid({v}, 'bigint'))").format(
            v=v, re=sql.Literal(casting.INTEGER_RE))
    if column.type is ColumnType.DECIMAL:
        return sql.SQL("({} ~ {})").format(v, sql.Literal(casting.DECIMAL_RE))
    if column.type is ColumnType.BOOLEAN:
        return sql.SQL("(lower({}) IN ({}))").format(v, _literals(casting.BOOL_TRUE + casting.BOOL_FALSE))
    return _date_valid(v, column.format)


def typed_value(v: sql.Composable, column: Column) -> sql.Composable:
    """The converted value, or NULL when it doesn't convert. CASE guarantees the cast only runs on
    values that passed validation, so a bad value can never raise an error mid-query."""
    if column.type is ColumnType.TEXT:
        return v
    if column.type is ColumnType.BOOLEAN:
        return sql.SQL("(CASE WHEN lower({v}) IN ({t}) THEN true WHEN lower({v}) IN ({f}) THEN false END)").format(
            v=v, t=_literals(casting.BOOL_TRUE), f=_literals(casting.BOOL_FALSE))
    if column.type is ColumnType.DATE:
        return sql.SQL("(CASE WHEN {valid} THEN ({iso})::date END)").format(
            valid=is_valid(v, column), iso=_iso_date(v, casting.DATE_FORMATS[column.format]))
    return sql.SQL("(CASE WHEN {valid} THEN ({v})::{t} END)").format(
        valid=is_valid(v, column), v=v, t=sql.SQL(PG_TYPES[column.type]))


def has_leading_zero(v: sql.Composable) -> sql.Composable:
    return sql.SQL("({} ~ {})").format(v, sql.Literal(casting.LEADING_ZERO_RE))


def is_ambiguous(v: sql.Composable, column: Column) -> sql.Composable:
    """Valid with the suggested day/month order AND with the swapped one (date_ambiguous check)."""
    swapped = casting.SWAPPED_FORMAT.get(column.format or "")
    if column.type is not ColumnType.DATE or swapped is None:
        return sql.SQL("false")
    return sql.SQL("({} AND {})").format(_date_valid(v, column.format), _date_valid(v, swapped))


# -- helpers ------------------------------------------------------------------------------------------

def _date_valid(v: sql.Composable, format_name: str) -> sql.Composable:
    fmt = casting.DATE_FORMATS[format_name]
    # Shape first, then rearrange to ISO and let PostgreSQL 16's pg_input_is_valid decide whether it's a
    # real calendar date (31/02 -> false, not an error). COALESCE turns "unknown month name" (NULL) into false.
    return sql.SQL("COALESCE(({v} ~ {shape} AND pg_input_is_valid({iso}, 'date')), false)").format(
        v=v, shape=sql.Literal(fmt.shape), iso=_iso_date(v, fmt))


def _iso_date(v: sql.Composable, fmt: casting.DateFormat) -> sql.Composable:
    year, day = _substr(v, fmt.year), _substr(v, fmt.day)
    if fmt.month_is_name:
        cases = sql.SQL(" ").join(
            sql.SQL("WHEN {} THEN {}").format(sql.Literal(name), sql.Literal(f"{number:02d}"))
            for number, name in enumerate(casting.MONTHS, start=1))
        month = sql.SQL("(CASE lower({}) {} END)").format(_substr(v, fmt.month), cases)
    else:
        month = _substr(v, fmt.month)
    return sql.SQL("({} || '-' || {} || '-' || {})").format(year, month, day)


def _substr(v: sql.Composable, span: tuple[int, int]) -> sql.Composable:
    start, end = span
    return sql.SQL("substr({}, {}, {})").format(v, sql.Literal(start + 1), sql.Literal(end - start))


def _literals(values: tuple[str, ...]) -> sql.Composable:
    return sql.SQL(", ").join(sql.Literal(value) for value in values)


def _text_array(values: tuple[str, ...]) -> sql.Composable:
    if not values:
        return sql.SQL("ARRAY[]::text[]")
    return sql.SQL("ARRAY[{}]::text[]").format(_literals(values))

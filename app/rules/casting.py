"""Converting raw text values to types: THE single definition of every casting rule.

Each rule is written here once, as data (regexes, word lists, date layouts). Two things use it:
  * the Python functions below (unit tests, and the parity test that compares them with SQL);
  * db/cast_sql.py, which compiles the same data into SQL expressions for checks and builds.
So a suggestion's check and its build can never disagree about whether a value converts.

All functions take a value that has already been trimmed and is non-empty, except trim/is_empty.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.rules.model import Column, ColumnType

# Explicit whitespace set. PostgreSQL's btrim(x) strips only spaces, Python's strip() strips all
# Unicode whitespace; both sides use exactly this set instead, so they agree.
WHITESPACE = " \t\n\r\f\v"

# fullmatch (not match) in Python: `$` alone would also match before a trailing newline.
# [0-9], not \d: Python's \d also matches non-ASCII digits like '४'; PostgreSQL's doesn't.
INTEGER_RE = r"^[+-]?[0-9]+$"
DECIMAL_RE = r"^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)$"
LEADING_ZERO_RE = r"^[+-]?0[0-9]"
BOOL_TRUE = ("y", "yes", "true", "t", "1")
BOOL_FALSE = ("n", "no", "false", "f", "0")
INT64_MIN, INT64_MAX = -(2**63), 2**63 - 1  # integers are stored as bigint; outside this they can't convert
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


@dataclass(frozen=True)
class DateFormat:
    """Where year, month and day sit in a fixed-width date string (0-based [start, end) offsets)."""
    shape: str                 # regex the whole value must match
    year: tuple[int, int]
    month: tuple[int, int]
    day: tuple[int, int]
    month_is_name: bool = False  # 'Jul' (case-insensitive) instead of '07'


DATE_FORMATS: dict[str, DateFormat] = {
    "DD/MM/YYYY": DateFormat(r"^[0-9]{2}/[0-9]{2}/[0-9]{4}$", year=(6, 10), month=(3, 5), day=(0, 2)),
    "MM/DD/YYYY": DateFormat(r"^[0-9]{2}/[0-9]{2}/[0-9]{4}$", year=(6, 10), month=(0, 2), day=(3, 5)),
    "DD-MM-YYYY": DateFormat(r"^[0-9]{2}-[0-9]{2}-[0-9]{4}$", year=(6, 10), month=(3, 5), day=(0, 2)),
    "MM-DD-YYYY": DateFormat(r"^[0-9]{2}-[0-9]{2}-[0-9]{4}$", year=(6, 10), month=(0, 2), day=(3, 5)),
    "YYYY-MM-DD": DateFormat(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", year=(0, 4), month=(5, 7), day=(8, 10)),
    "DD-Mon-YYYY": DateFormat(r"^[0-9]{2}-[A-Za-z]{3}-[0-9]{4}$", year=(7, 11), month=(3, 6), day=(0, 2),
                              month_is_name=True),
}

# Day-first and month-first layouts that can be confused with each other (the date_ambiguous check).
SWAPPED_FORMAT = {"DD/MM/YYYY": "MM/DD/YYYY", "MM/DD/YYYY": "DD/MM/YYYY",
                  "DD-MM-YYYY": "MM-DD-YYYY", "MM-DD-YYYY": "DD-MM-YYYY"}


def trim(raw: str | None) -> str | None:
    return None if raw is None else raw.strip(WHITESPACE)


def is_empty(raw: str | None, empty_values: tuple[str, ...]) -> bool:
    """Missing, only whitespace, or (after trimming) one of the column's empty_values."""
    value = trim(raw)
    return value is None or value == "" or value in empty_values


def is_valid(value: str, column: Column) -> bool:
    if column.type is ColumnType.TEXT:
        return True
    if column.type is ColumnType.INTEGER:
        return re.fullmatch(INTEGER_RE, value) is not None and INT64_MIN <= int(value) <= INT64_MAX
    if column.type is ColumnType.DECIMAL:
        return re.fullmatch(DECIMAL_RE, value) is not None
    if column.type is ColumnType.BOOLEAN:
        return value.lower() in BOOL_TRUE or value.lower() in BOOL_FALSE
    return parse_date(value, column.format) is not None


def convert(value: str, column: Column) -> str | int | Decimal | bool | date:
    """The typed value of a valid, trimmed, non-empty value."""
    if column.type is ColumnType.INTEGER:
        return int(value)
    if column.type is ColumnType.DECIMAL:
        return Decimal(value)
    if column.type is ColumnType.BOOLEAN:
        return value.lower() in BOOL_TRUE
    if column.type is ColumnType.DATE:
        return parse_date(value, column.format)
    return value


def parse_date(value: str, format_name: str | None) -> date | None:
    """The date `value` denotes in `format_name`, or None if it doesn't match or isn't a real date."""
    fmt = DATE_FORMATS.get(format_name or "")
    if fmt is None or re.fullmatch(fmt.shape, value) is None:
        return None
    month_text = value[slice(*fmt.month)]
    if fmt.month_is_name:
        if month_text.lower() not in MONTHS:
            return None
        month = MONTHS.index(month_text.lower()) + 1
    else:
        month = int(month_text)
    try:
        return date(int(value[slice(*fmt.year)]), month, int(value[slice(*fmt.day)]))
    except ValueError:  # 31/02, 29/02 outside leap years, month 13, year 0 ...
        return None


def has_leading_zero(value: str) -> bool:
    """A zero followed by another digit at the start ('000123', '07.5'); '0' and '0.5' are fine."""
    return re.match(LEADING_ZERO_RE, value) is not None


def is_ambiguous(value: str, format_name: str) -> bool:
    """Valid in `format_name` AND in its day/month-swapped twin: the data can't tell which is right."""
    swapped = SWAPPED_FORMAT.get(format_name)
    return (swapped is not None and parse_date(value, format_name) is not None
            and parse_date(value, swapped) is not None)

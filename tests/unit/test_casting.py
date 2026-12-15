from datetime import date
from decimal import Decimal

import pytest

from app.rules import casting
from app.rules.model import Column, ColumnType, Meaning


def c(typ: ColumnType, fmt: str | None = None, empty_values=()) -> Column:
    return Column("V", Meaning.OTHER, typ, True, False, format=fmt, empty_values=tuple(empty_values))


INTEGER, DECIMAL, BOOLEAN, TEXT = (c(ColumnType.INTEGER), c(ColumnType.DECIMAL), c(ColumnType.BOOLEAN),
                                   c(ColumnType.TEXT))


# -- trimming and emptiness -----------------------------------------------------------------------

def test_trim_removes_all_ascii_whitespace_not_just_spaces():
    assert casting.trim("\t 78 \n\r") == "78"
    assert casting.trim(None) is None


@pytest.mark.parametrize("raw", [None, "", "   ", "\t\n"])
def test_missing_blank_and_whitespace_are_empty(raw):
    assert casting.is_empty(raw, ())


def test_empty_values_count_as_empty_after_trimming():
    assert casting.is_empty(" AB ", ("AB",))
    assert not casting.is_empty("ab", ("AB",))  # exact match, case-sensitive
    assert not casting.is_empty("78", ("AB",))


# -- integer ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["-12", "0078", "+5", "0", "9223372036854775807"])
def test_valid_integers(value):
    assert casting.is_valid(value, INTEGER)


@pytest.mark.parametrize("value", ["1,000", "7.0", "78.5", "AB", "1_000", "४", "9223372036854775808", "+", "1e3"])
def test_invalid_integers(value):
    assert not casting.is_valid(value, INTEGER)


def test_integer_converts_keeping_value():
    assert casting.convert("0078", INTEGER) == 78


# -- decimal ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["78.5", ".5", "100", "-0.25", "5.", "+1.0"])
def test_valid_decimals(value):
    assert casting.is_valid(value, DECIMAL)


@pytest.mark.parametrize("value", [".", "1.2.3", "1,5", "NaN", "Infinity", "1e3", "AB", ""])
def test_invalid_decimals(value):
    assert not casting.is_valid(value, DECIMAL)


def test_decimal_converts_exactly():
    assert casting.convert("78.5", DECIMAL) == Decimal("78.5")


# -- boolean ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("value,expected", [("y", True), ("YES", True), ("True", True), ("t", True), ("1", True),
                                            ("N", False), ("no", False), ("FALSE", False), ("f", False), ("0", False)])
def test_booleans(value, expected):
    assert casting.is_valid(value, BOOLEAN)
    assert casting.convert(value, BOOLEAN) is expected


@pytest.mark.parametrize("value", ["P", "A", "maybe", "2", "yess"])
def test_invalid_booleans(value):
    assert not casting.is_valid(value, BOOLEAN)


# -- dates ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("fmt,value,expected", [
    ("DD/MM/YYYY", "15/06/2026", date(2026, 6, 15)),
    ("MM/DD/YYYY", "06/15/2026", date(2026, 6, 15)),
    ("DD-MM-YYYY", "15-06-2026", date(2026, 6, 15)),
    ("MM-DD-YYYY", "06-15-2026", date(2026, 6, 15)),
    ("YYYY-MM-DD", "2026-06-15", date(2026, 6, 15)),
    ("DD-Mon-YYYY", "05-Jul-2026", date(2026, 7, 5)),
    ("DD/MM/YYYY", "29/02/2024", date(2024, 2, 29)),
])
def test_valid_dates(fmt, value, expected):
    column = c(ColumnType.DATE, fmt)
    assert casting.is_valid(value, column)
    assert casting.convert(value, column) == expected


@pytest.mark.parametrize("fmt,value", [
    ("DD/MM/YYYY", "31/02/2026"),       # not a real date
    ("DD/MM/YYYY", "29/02/2026"),       # not a leap year
    ("DD/MM/YYYY", "2026-06-29"),       # wrong format (the 125 GV attendance values)
    ("DD/MM/YYYY", "15-06-2026"),       # wrong separator
    ("DD/MM/YYYY", "5/6/2026"),         # format needs two digits
    ("DD/MM/YYYY", "15/13/2026"),       # month 13
    ("DD/MM/YYYY", "01/01/0000"),       # year zero
    ("YYYY-MM-DD", "2026-6-15"),
    ("DD-Mon-YYYY", "05-Jux-2026"),
    ("DD-Mon-YYYY", "05-07-2026"),
])
def test_invalid_dates(fmt, value):
    assert not casting.is_valid(value, c(ColumnType.DATE, fmt))


def test_month_abbreviation_is_case_insensitive():
    # Assumption (open question 8): letter case of the month name doesn't change its meaning.
    assert casting.convert("05-JUL-2026", c(ColumnType.DATE, "DD-Mon-YYYY")) == date(2026, 7, 5)


# -- leading zeros and ambiguous dates --------------------------------------------------------------

@pytest.mark.parametrize("value,expected", [("000123", True), ("07.5", True), ("-007", True),
                                            ("0", False), ("0.5", False), ("123", False), ("00", True)])
def test_leading_zero(value, expected):
    assert casting.has_leading_zero(value) is expected


@pytest.mark.parametrize("fmt,value,expected", [
    ("DD/MM/YYYY", "06/07/2026", True),     # 6 July or June 7: can't tell
    ("DD/MM/YYYY", "15/06/2026", False),    # 15 can only be a day
    ("MM-DD-YYYY", "06-07-2026", True),
    ("DD/MM/YYYY", "12/12/2026", True),     # same both ways, still no evidence of order
])
def test_ambiguous_dates(fmt, value, expected):
    assert casting.is_ambiguous(value, fmt) is expected


def test_only_day_month_formats_can_be_ambiguous():
    assert casting.SWAPPED_FORMAT == {"DD/MM/YYYY": "MM/DD/YYYY", "MM/DD/YYYY": "DD/MM/YYYY",
                                      "DD-MM-YYYY": "MM-DD-YYYY", "MM-DD-YYYY": "DD-MM-YYYY"}


def test_text_is_always_valid_and_trimmed_value_is_kept():
    assert casting.is_valid("anything at all", TEXT)
    assert casting.convert("Needs practice", TEXT) == "Needs practice"

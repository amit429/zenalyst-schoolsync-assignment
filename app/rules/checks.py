"""Turn the counts measured in the database into check results and a decision.

The database (db/check_sql.py) only counts: how many values were empty, failed to convert, repeated...
Everything that is a *judgement* (thresholds, which checks apply, pass/fail, the decision) lives here as
plain functions, so it is unit-tested without a database.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from app.rules.casting import SWAPPED_FORMAT
from app.rules.model import NUMERIC_TYPES, Column, ColumnType, id_columns

CAST_TOLERANCE = 0.001  # a column passes type_cast if at most 1 in 1,000 non-empty values fail to convert
SAMPLE_LIMIT = 10

# Checks a person can't wave through on approval: the data itself must support the design.
DATA_CHECKS = frozenset({"column_exists", "type_cast", "not_empty", "id_present", "id_not_empty", "id_unique"})
# Checks a person may accept: leading_zeros, date_ambiguous (the data can't prove the design wrong).

Decision = Literal["approved", "needs_review", "rejected"]
Sample = dict[str, Any]  # {"source_file": str, "source_row": int}


@dataclass(frozen=True)
class ColumnStats:
    """Counts for one suggested column, measured over the dataset's raw rows."""
    present: bool              # the key appears in at least one raw row
    empty: int                 # rows where the value is empty (missing, blank, or an empty_value)
    nonempty: int
    cast_failed: int           # non-empty values that don't convert to the suggested type
    leading_zero: int          # non-empty values like '000123'
    ambiguous_checked: int     # non-empty values valid in the suggested date format
    ambiguous: int             # ... that are ALSO valid with day and month swapped
    samples: dict[str, list[Sample]] = field(default_factory=dict)  # failing rows per check name


@dataclass(frozen=True)
class TableStats:
    id_empty: int              # rows where some ID column is empty
    id_full: int               # rows with every ID column filled
    id_duplicates: int         # full-ID rows whose ID repeats an earlier row
    samples: dict[str, list[Sample]] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckStats:
    rows: int
    columns: tuple[ColumnStats, ...]  # same order as the design's columns
    table: TableStats


@dataclass(frozen=True)
class CheckResult:
    check: str
    column: str | None         # source_name for column checks, None for table checks
    passed: bool
    checked: int
    failed: int
    sample_rows: list[Sample]

    @property
    def failure_rate(self) -> float:
        return self.failed / self.checked if self.checked else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"check": self.check, "column": self.column, "passed": self.passed, "checked": self.checked,
                "failed": self.failed, "failure_rate": self.failure_rate, "sample_rows": self.sample_rows}


def evaluate(design: Sequence[Column], stats: CheckStats) -> list[CheckResult]:
    """Every applicable check, in the spec's order: column checks per column, then table checks."""
    results: list[CheckResult] = []
    for column, cs in zip(design, stats.columns):
        name = column.source_name
        results.append(_result("column_exists", name, cs.present, 1, 0 if cs.present else 1, []))
        if column.type is not ColumnType.TEXT:
            rate_ok = cs.cast_failed <= CAST_TOLERANCE * cs.nonempty
            results.append(_result("type_cast", name, rate_ok, cs.nonempty, cs.cast_failed, cs.samples))
        if column.type in NUMERIC_TYPES:
            results.append(_result("leading_zeros", name, cs.leading_zero == 0, cs.nonempty, cs.leading_zero,
                                   cs.samples))
        if column.type is ColumnType.DATE and column.format in SWAPPED_FORMAT:
            # Fails only when nothing in the data shows which order is right.
            all_ambiguous = cs.ambiguous_checked > 0 and cs.ambiguous == cs.ambiguous_checked
            results.append(_result("date_ambiguous", name, not all_ambiguous, cs.ambiguous_checked, cs.ambiguous,
                                   cs.samples))
        if not column.can_be_empty:
            results.append(_result("not_empty", name, cs.empty == 0, stats.rows, cs.empty, cs.samples))

    has_id = bool(id_columns(design))
    results.append(_result("id_present", None, has_id, 1, 0 if has_id else 1, []))
    if has_id:
        t = stats.table
        results.append(_result("id_not_empty", None, t.id_empty == 0, stats.rows, t.id_empty, t.samples))
        results.append(_result("id_unique", None, t.id_duplicates == 0, t.id_full, t.id_duplicates, t.samples))
    return results


def decide(checks: Sequence[CheckResult], needs_person: bool) -> Decision:
    if any(c.check == "column_exists" and not c.passed for c in checks):
        return "rejected"      # the suggestion names a column the file doesn't have
    if needs_person or any(not c.passed for c in checks):
        return "needs_review"
    return "approved"


def data_checks_pass(checks: Sequence[CheckResult]) -> bool:
    """Approval may accept judgement checks and person-needing changes, but never failing data checks."""
    return all(c.passed for c in checks if c.check in DATA_CHECKS)


def _result(check: str, column: str | None, passed: bool, checked: int, failed: int,
            samples: dict[str, list[Sample]] | list[Sample]) -> CheckResult:
    rows = samples if isinstance(samples, list) else samples.get(check, [])
    return CheckResult(check, column, passed, checked, failed, list(rows[:SAMPLE_LIMIT]))

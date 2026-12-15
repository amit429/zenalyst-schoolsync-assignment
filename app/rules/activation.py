"""May a version become the one readers see? (bonus)

Refuse if any row the active version loaded would be rejected by the new one, or if, over rows both
loaded, the total of any integer/decimal column present in both (same meaning) changes. Widening
integers to decimals passes: 78 and 78.0 are equal, and totals are compared as exact numerics.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class TotalComparison:
    meaning: str
    active_total: Decimal | None
    new_total: Decimal | None


@dataclass(frozen=True)
class ActivationVerdict:
    ok: bool
    problems: list[str] = field(default_factory=list)


def verdict(lost_rows: int, totals: list[TotalComparison]) -> ActivationVerdict:
    problems = []
    if lost_rows:
        problems.append(f"{lost_rows} row{'s' if lost_rows != 1 else ''} loaded by the active version would be "
                        "rejected by this one.")
    for t in totals:
        if t.active_total != t.new_total:
            problems.append(f"The total of {t.meaning} would change from {t.active_total} to {t.new_total}.")
    return ActivationVerdict(not problems, problems)

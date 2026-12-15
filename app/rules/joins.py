"""Is a join safe? Decided from measured counts, never from column names (brief rule 15).

A join double-counts when some left row matches more than one right row: e.g. marks joined to a student
list in which one student appears twice. Such a join is never safe (rule 16), however well it matches.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SAFE_MATCH_RATE = 0.95


@dataclass(frozen=True)
class JoinStats:
    left_rows: int
    right_rows: int
    left_nonempty: int      # left rows whose join value isn't empty (empty values never match)
    left_matched: int       # ... that find at least one right row
    left_unique: bool       # no non-empty value repeats on the left
    right_unique: bool
    double_counts: bool     # some left row matches more than one right row


_KINDS = {(True, True): "one_to_one", (False, True): "many_to_one", (True, False): "one_to_many",
          (False, False): "many_to_many"}


def classify(stats: JoinStats) -> dict[str, Any]:
    """The openapi join-check response."""
    match_rate = stats.left_matched / stats.left_nonempty if stats.left_nonempty else 0.0
    safe = not stats.double_counts and match_rate >= SAFE_MATCH_RATE
    return {"left_rows": stats.left_rows, "right_rows": stats.right_rows, "left_unique": stats.left_unique,
            "right_unique": stats.right_unique, "match_rate": match_rate,
            "kind": _KINDS[(stats.left_unique, stats.right_unique)], "double_counts": stats.double_counts,
            "decision": "safe" if safe else "unsafe"}

"""Design identity and what changed between versions.

A version is identified by a hash of its *normalised* design, so "the same design" means the same in
substance: AI confidence, column order and the order/duplication of empty_values don't count.
compare() classifies the change from the latest saved version and says whether it needs a person.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.rules.model import Column, ColumnType


@dataclass(frozen=True)
class ChangeAssessment:
    change_type: str | None   # None: identical to the latest version (nothing changed)
    needs_person: bool


def normalise_column(column: Column) -> dict[str, Any]:
    return {
        "source_name": column.source_name,
        "meaning": column.meaning.value,
        "type": column.type.value,
        "can_be_empty": column.can_be_empty,
        "part_of_id": column.part_of_id,
        "format": column.format if column.type is ColumnType.DATE else None,  # meaningless for other types
        "empty_values": sorted(set(column.empty_values)),
        # confidence deliberately left out: it describes the AI's guess, not the design
    }


def normalise(design: Sequence[Column]) -> list[dict[str, Any]]:
    """Order-independent canonical form: columns are matched by source_name everywhere."""
    return sorted((normalise_column(c) for c in design), key=lambda c: c["source_name"])


def design_hash(design: Sequence[Column]) -> str:
    canonical = json.dumps(normalise(design), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def compare(previous: Sequence[Column] | None, new: Sequence[Column]) -> ChangeAssessment:
    if previous is None:
        return ChangeAssessment("first_version", False)
    old = {c["source_name"]: c for c in normalise(previous)}
    cur = {c["source_name"]: c for c in normalise(new)}
    if old == cur:
        return ChangeAssessment(None, False)

    added = sorted(cur.keys() - old.keys())
    removed = sorted(old.keys() - cur.keys())
    changed = [name for name in old.keys() & cur.keys() if old[name] != cur[name]]
    renamed: dict[str, str] = {}

    if added and not removed and not changed:
        change_type = "column_added"
    elif removed and not added and not changed:
        change_type = "column_removed"
    elif (len(added) == 1 and len(removed) == 1 and not changed
          and _same(old[removed[0]], cur[added[0]], "meaning", "type")):
        change_type = "column_renamed"
        renamed = {removed[0]: added[0]}
    elif not added and not removed and all(_only_widened(old[n], cur[n]) for n in changed):
        change_type = "type_widened"
    else:
        change_type = "other"

    # The ID is compared by column, following a rename: renaming an ID column keeps the ID unchanged.
    old_id = {renamed.get(name, name) for name, c in old.items() if c["part_of_id"]}
    new_id = {name for name, c in cur.items() if c["part_of_id"]}
    needs_person = (
        change_type == "other"
        # dropping a required column (a renamed column isn't dropped: its data continues under the new name)
        or any(not old[name]["can_be_empty"] for name in removed if name not in renamed)
        or old_id != new_id
    )
    return ChangeAssessment(change_type, needs_person)


def _same(a: dict[str, Any], b: dict[str, Any], *fields: str) -> bool:
    return all(a[f] == b[f] for f in fields)


def _only_widened(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """integer -> decimal, with every other field unchanged (whole numbers are valid decimals)."""
    rest_old = {k: v for k, v in old.items() if k != "type"}
    rest_new = {k: v for k, v in new.items() if k != "type"}
    return old["type"] == "integer" and new["type"] == "decimal" and rest_old == rest_new

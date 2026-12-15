"""The table design vocabulary: what a column is, and which designs are well-formed."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Meaning(StrEnum):
    """What a column means (fixed list from openapi.yaml). Clean-table columns are named by meaning."""
    STUDENT_ID = "student_id"
    STUDENT_NAME = "student_name"
    CLASS = "class"
    SECTION = "section"
    DATE_OF_BIRTH = "date_of_birth"
    ADMISSION_DATE = "admission_date"
    HOUSE = "house"
    CLASS_TEACHER = "class_teacher"
    ROOM = "room"
    CLASS_STRENGTH = "class_strength"
    DATE = "date"
    ATTENDANCE_STATUS = "attendance_status"
    SUBJECT = "subject"
    EXAM = "exam"
    EXAM_DATE = "exam_date"
    MARKS = "marks"
    MAX_MARKS = "max_marks"
    REMARKS = "remarks"
    OTHER = "other"


class ColumnType(StrEnum):
    TEXT = "text"
    INTEGER = "integer"
    DECIMAL = "decimal"
    DATE = "date"
    BOOLEAN = "boolean"


NUMERIC_TYPES = frozenset({ColumnType.INTEGER, ColumnType.DECIMAL})
DATE_FORMAT_NAMES = ("DD/MM/YYYY", "MM/DD/YYYY", "DD-MM-YYYY", "MM-DD-YYYY", "YYYY-MM-DD", "DD-Mon-YYYY")
DATASET_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
SOURCE_NAME_MAX = 200


@dataclass(frozen=True)
class Column:
    source_name: str           # key in raw row_data; only ever used as a bound value, never an identifier
    meaning: Meaning
    type: ColumnType
    can_be_empty: bool
    part_of_id: bool
    format: str | None = None  # date columns only
    empty_values: tuple[str, ...] = ()
    confidence: float | None = None  # AI metadata: kept for display, ignored when comparing designs

    def to_dict(self) -> dict[str, Any]:
        """The openapi `Column` shape."""
        out: dict[str, Any] = {
            "source_name": self.source_name, "meaning": self.meaning.value, "type": self.type.value,
            "can_be_empty": self.can_be_empty, "part_of_id": self.part_of_id,
            "empty_values": list(self.empty_values),
        }
        if self.format is not None:
            out["format"] = self.format
        if self.confidence is not None:
            out["confidence"] = self.confidence
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Column:
        return cls(
            source_name=data["source_name"], meaning=Meaning(data["meaning"]), type=ColumnType(data["type"]),
            can_be_empty=data["can_be_empty"], part_of_id=data["part_of_id"], format=data.get("format"),
            empty_values=tuple(data.get("empty_values") or ()), confidence=data.get("confidence"),
        )


Design = tuple[Column, ...]


class DesignError(Exception):
    """A design that can't be checked at all (the 422 cases). Carries every problem found."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def validate_design(columns: Sequence[Column]) -> None:
    """Raise DesignError listing every structural problem (not data problems: those are checks)."""
    problems: list[str] = []
    if not columns:
        problems.append("A design needs at least one column.")
    seen_names: set[str] = set()
    seen_meanings: set[Meaning] = set()
    for column in columns:
        name = column.source_name
        if not 1 <= len(name) <= SOURCE_NAME_MAX:
            problems.append(f"Column names must be 1 to {SOURCE_NAME_MAX} characters (got {len(name)}).")
        if name in seen_names:
            problems.append(f"Column {name!r} appears more than once.")
        if column.meaning in seen_meanings:
            problems.append(f"Meaning {column.meaning.value!r} is used by more than one column.")
        if column.type is ColumnType.DATE and column.format not in DATE_FORMAT_NAMES:
            problems.append(f"Date column {name!r} needs a format, one of {', '.join(DATE_FORMAT_NAMES)}.")
        seen_names.add(name)
        seen_meanings.add(column.meaning)
    if problems:
        raise DesignError(problems)


def id_columns(design: Sequence[Column]) -> tuple[Column, ...]:
    return tuple(column for column in design if column.part_of_id)

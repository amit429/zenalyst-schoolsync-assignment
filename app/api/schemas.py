"""Request bodies, mirroring openapi.yaml. Pydantic rejects wrong shapes/types (-> 422 problem+json);
semantic rules (duplicate names, date formats) are checked by rules.model.validate_design."""
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, StrictBool, StrictStr

from app.rules.model import SOURCE_NAME_MAX, Column, ColumnType, Meaning

MAX_COLUMNS = 100  # PostgreSQL caps a SELECT list at 1664 items; the check query uses up to ~8 per column

DatasetName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
SourceName = Annotated[StrictStr, Field(min_length=1, max_length=SOURCE_NAME_MAX)]


class ColumnIn(BaseModel):
    source_name: SourceName
    meaning: Meaning
    type: ColumnType
    format: StrictStr | None = None
    can_be_empty: StrictBool
    part_of_id: StrictBool
    empty_values: list[StrictStr] = []
    confidence: Annotated[float, Field(ge=0, le=1)] | None = None

    def to_column(self) -> Column:
        return Column(source_name=self.source_name, meaning=self.meaning, type=self.type,
                      can_be_empty=self.can_be_empty, part_of_id=self.part_of_id, format=self.format,
                      empty_values=tuple(self.empty_values), confidence=self.confidence)


class SuggestionIn(BaseModel):
    tenant_id: StrictStr | None = None
    dataset: DatasetName
    # Length is enforced in the service (clear message) rather than by Pydantic's generic one.
    columns: list[ColumnIn]


class ColumnOverride(BaseModel):
    """Fields a person changes on approval; only the fields actually sent are applied."""
    source_name: StrictStr
    meaning: Meaning | None = None
    type: ColumnType | None = None
    format: StrictStr | None = None
    can_be_empty: StrictBool | None = None
    part_of_id: StrictBool | None = None
    empty_values: list[StrictStr] | None = None


class ApprovalIn(BaseModel):
    approved_by: StrictStr | None = None
    columns: list[ColumnOverride] = []

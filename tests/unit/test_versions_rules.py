import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.rules.model import Column, ColumnType, Meaning
from app.rules.versions import ChangeAssessment, compare, design_hash

ROLL = Column("Roll_No", Meaning.STUDENT_ID, ColumnType.TEXT, False, True)
MARKS = Column("Marks", Meaning.MARKS, ColumnType.INTEGER, True, False, empty_values=("AB",), confidence=0.9)
HOUSE = Column("House", Meaning.HOUSE, ColumnType.TEXT, True, False)
DOB = Column("DOB", Meaning.DATE_OF_BIRTH, ColumnType.DATE, False, False, format="DD-MM-YYYY")


def test_hash_ignores_confidence_column_order_and_empty_value_order():
    base = design_hash((ROLL, MARKS))
    assert design_hash((MARKS, ROLL)) == base
    assert design_hash((ROLL, replace(MARKS, confidence=0.1))) == base
    assert design_hash((ROLL, replace(MARKS, empty_values=("AB", "AB")))) == base
    assert design_hash((ROLL, replace(MARKS, empty_values=("-", "AB")))) == design_hash(
        (ROLL, replace(MARKS, empty_values=("AB", "-"))))


def test_hash_changes_with_any_real_field():
    base = design_hash((ROLL, MARKS))
    for changed in (replace(MARKS, type=ColumnType.DECIMAL), replace(MARKS, can_be_empty=False),
                    replace(MARKS, part_of_id=True), replace(MARKS, meaning=Meaning.OTHER),
                    replace(MARKS, empty_values=())):
        assert design_hash((ROLL, changed)) != base


def test_format_only_matters_for_dates():
    assert design_hash((replace(MARKS, format="DD/MM/YYYY"),)) == design_hash((MARKS,))
    assert design_hash((DOB,)) != design_hash((replace(DOB, format="DD/MM/YYYY"),))


def test_first_version():
    assert compare(None, (ROLL,)) == ChangeAssessment("first_version", False)


def test_identical_design_is_no_change():
    assert compare((ROLL, MARKS), (MARKS, replace(ROLL, confidence=0.5))) == ChangeAssessment(None, False)


def test_column_added():
    assert compare((ROLL,), (ROLL, HOUSE)) == ChangeAssessment("column_added", False)


def test_added_id_column_changes_the_id_and_needs_a_person():
    assert compare((ROLL,), (ROLL, replace(HOUSE, part_of_id=True))) == ChangeAssessment("column_added", True)


def test_column_removed_that_could_be_empty():
    assert compare((ROLL, HOUSE), (ROLL,)) == ChangeAssessment("column_removed", False)


def test_removing_a_required_column_needs_a_person():
    assert compare((ROLL, DOB), (ROLL,)) == ChangeAssessment("column_removed", True)


def test_column_renamed_same_meaning_and_type():
    assert compare((ROLL, HOUSE), (ROLL, replace(HOUSE, source_name="House_Name"))) == \
        ChangeAssessment("column_renamed", False)


def test_renaming_an_id_column_keeps_the_id():
    assert compare((ROLL, MARKS), (replace(ROLL, source_name="Roll"), MARKS)) == \
        ChangeAssessment("column_renamed", False)


def test_rename_with_different_type_is_other():
    renamed = replace(HOUSE, source_name="House_Name", type=ColumnType.INTEGER)
    assert compare((ROLL, HOUSE), (ROLL, renamed)) == ChangeAssessment("other", True)


def test_type_widened_integer_to_decimal():
    assert compare((ROLL, MARKS), (ROLL, replace(MARKS, type=ColumnType.DECIMAL))) == \
        ChangeAssessment("type_widened", False)


def test_narrowing_decimal_to_integer_is_other():
    wide = replace(MARKS, type=ColumnType.DECIMAL)
    assert compare((ROLL, wide), (ROLL, MARKS)) == ChangeAssessment("other", True)


@pytest.mark.parametrize("change", [dict(can_be_empty=False), dict(empty_values=()), dict(meaning=Meaning.OTHER),
                                    dict(type=ColumnType.TEXT)])
def test_any_other_field_change_is_other(change):
    assert compare((ROLL, MARKS), (ROLL, replace(MARKS, **change))) == ChangeAssessment("other", True)


def test_widening_plus_another_change_is_other():
    assert compare((ROLL, MARKS), (ROLL, replace(MARKS, type=ColumnType.DECIMAL), HOUSE)).change_type == "other"


def test_changing_which_columns_form_the_id_needs_a_person():
    assert compare((ROLL, MARKS), (ROLL, replace(MARKS, part_of_id=True))) == ChangeAssessment("other", True)


def _load(term, name, overrides=None):
    data = json.loads((Path("suggestions") / f"term_{term}" / f"{name}.json").read_text())["columns"]
    columns = [Column.from_dict(c) for c in data]
    for override in overrides or []:
        fields = {k: tuple(v) if k == "empty_values" else ColumnType(v) if k == "type" else v
                  for k, v in override.items() if k != "source_name"}
        columns = [replace(c, **fields) if c.source_name == override["source_name"] else c for c in columns]
    return tuple(columns)


def test_term2_green_valley_marks_is_a_widening_despite_new_confidence():
    term1 = _load(1, "green_valley_exam_marks", [{"source_name": "Marks", "empty_values": ["AB"]},
                                                 {"source_name": "Subject", "part_of_id": True},
                                                 {"source_name": "Exam", "part_of_id": True}])
    assert compare(term1, _load(2, "green_valley_exam_marks")) == ChangeAssessment("type_widened", False)


def test_term2_sunrise_students_drops_a_required_column():
    assert compare(_load(1, "sunrise_students"), _load(2, "sunrise_students")) == \
        ChangeAssessment("column_removed", True)


def test_term2_green_valley_students_adds_house():
    term1 = _load(1, "green_valley_students", [{"source_name": "Roll_No", "type": "text"},
                                               {"source_name": "Section", "part_of_id": True}])
    assert compare(term1, _load(2, "green_valley_students")) == ChangeAssessment("column_added", False)


def test_term2_sunrise_attendance_changes_the_id():
    assert compare(_load(1, "sunrise_attendance"), _load(2, "sunrise_attendance")).needs_person

import pytest

from app.rules.model import Column, ColumnType, DesignError, Meaning, validate_design


def col(name="A", meaning=Meaning.OTHER, typ=ColumnType.TEXT, **kw) -> Column:
    return Column(source_name=name, meaning=meaning, type=typ, can_be_empty=kw.pop("empty", True),
                  part_of_id=kw.pop("pid", False), **kw)


def problems_of(columns) -> list[str]:
    with pytest.raises(DesignError) as caught:
        validate_design(columns)
    return caught.value.problems


def test_a_valid_design_passes():
    validate_design([col("Roll_No", Meaning.STUDENT_ID, pid=True, empty=False),
                     col("Date", Meaning.DATE, ColumnType.DATE, format="DD/MM/YYYY")])


def test_empty_design_rejected():
    assert problems_of([])


def test_date_without_format_rejected_and_names_the_column():
    [problem] = problems_of([col("Exam_Date", Meaning.EXAM_DATE, ColumnType.DATE)])
    assert "Exam_Date" in problem


def test_date_with_unknown_format_rejected():
    assert problems_of([col("D", Meaning.DATE, ColumnType.DATE, format="YYYY/DD/MM")])


def test_duplicate_source_name_rejected():
    [problem] = problems_of([col("A", Meaning.SUBJECT), col("A", Meaning.EXAM)])
    assert "'A'" in problem


def test_duplicate_meaning_rejected():
    [problem] = problems_of([col("A", Meaning.MARKS), col("B", Meaning.MARKS)])
    assert "marks" in problem


@pytest.mark.parametrize("name", ["", "x" * 201])
def test_source_name_length_limits(name):
    assert problems_of([col(name)])


def test_two_hundred_character_name_is_fine():
    validate_design([col("x" * 200)])


def test_every_problem_is_reported_at_once():
    problems = problems_of([col("A", Meaning.MARKS), col("A", Meaning.MARKS),
                            col("D", Meaning.DATE, ColumnType.DATE)])
    assert len(problems) == 3


def test_column_round_trips_through_dict():
    c = col("Marks", Meaning.MARKS, ColumnType.INTEGER, empty_values=("AB",), confidence=0.9)
    assert Column.from_dict(c.to_dict()) == c
    assert c.to_dict()["type"] == "integer" and c.to_dict()["empty_values"] == ["AB"]


# -- design size limit and a person's overrides ----------------------------------------------------------

from app.rules.model import MAX_COLUMNS, apply_overrides  # noqa: E402

ROLL = Column("Roll_No", Meaning.STUDENT_ID, ColumnType.INTEGER, False, True, confidence=0.8)
MARKS = Column("Marks", Meaning.MARKS, ColumnType.INTEGER, True, False)


def test_more_than_max_columns_is_a_problem():
    columns = [col(f"C{i}") for i in range(MAX_COLUMNS + 1)]
    assert any(str(MAX_COLUMNS) in p for p in problems_of(columns))


def test_overrides_change_only_the_fields_sent():
    merged = apply_overrides((ROLL, MARKS), [{"source_name": "Roll_No", "type": "text"},
                                             {"source_name": "Marks", "empty_values": ["AB"], "meaning": "marks"}])
    assert merged[0] == Column("Roll_No", Meaning.STUDENT_ID, ColumnType.TEXT, False, True, confidence=0.8)
    assert merged[1].empty_values == ("AB",) and merged[1].type is ColumnType.INTEGER


def test_no_overrides_keeps_the_design():
    assert apply_overrides((ROLL, MARKS), []) == [ROLL, MARKS]


def test_override_for_an_unknown_column_is_a_problem():
    with pytest.raises(DesignError, match="'Nope'"):
        apply_overrides((ROLL,), [{"source_name": "Nope", "type": "text"}])


@pytest.mark.parametrize("field", ["meaning", "type", "can_be_empty", "part_of_id", "empty_values"])
def test_null_override_values_are_problems_not_crashes(field):
    with pytest.raises(DesignError, match=field):
        apply_overrides((ROLL,), [{"source_name": "Roll_No", field: None}])


def test_format_may_be_cleared_with_null():
    dated = Column("D", Meaning.DATE, ColumnType.DATE, True, False, format="DD/MM/YYYY")
    assert apply_overrides((dated,), [{"source_name": "D", "type": "text", "format": None}])[0].format is None

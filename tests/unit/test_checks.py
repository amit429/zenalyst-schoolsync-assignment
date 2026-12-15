import pytest

from app.rules.checks import (CheckStats, ColumnStats, TableStats, data_checks_pass, decide, evaluate)
from app.rules.model import Column, ColumnType, Meaning

S1 = [{"source_file": "f.csv", "source_row": 1}]


def col(name, typ=ColumnType.TEXT, *, empty=True, pid=False, fmt=None, meaning=None):
    return Column(name, meaning or Meaning.OTHER, typ, empty, pid, format=fmt)


def cstats(**kw) -> ColumnStats:
    base = dict(present=True, empty=0, nonempty=100, cast_failed=0, leading_zero=0,
                ambiguous_checked=0, ambiguous=0, samples={})
    base.update(kw)
    return ColumnStats(**base)


def stats(columns, rows=100, **table) -> CheckStats:
    base = dict(id_empty=0, id_full=rows, id_duplicates=0, samples={})
    base.update(table)
    return CheckStats(rows=rows, columns=tuple(columns), table=TableStats(**base))


def find(results, check, column=None):
    return next(r for r in results if r.check == check and r.column == column)


def test_order_is_column_checks_in_column_order_then_table_checks():
    design = (col("Roll", ColumnType.INTEGER, empty=False, pid=True, meaning=Meaning.STUDENT_ID),
              col("Date", ColumnType.DATE, fmt="DD/MM/YYYY", meaning=Meaning.DATE), col("Note"))
    results = evaluate(design, stats([cstats(), cstats(), cstats()]))
    assert [(r.check, r.column) for r in results] == [
        ("column_exists", "Roll"), ("type_cast", "Roll"), ("leading_zeros", "Roll"), ("not_empty", "Roll"),
        ("column_exists", "Date"), ("type_cast", "Date"), ("date_ambiguous", "Date"),
        ("column_exists", "Note"),
        ("id_present", None), ("id_not_empty", None), ("id_unique", None),
    ]


def test_id_checks_are_omitted_without_id_columns_but_id_present_fails():
    results = evaluate((col("A"),), stats([cstats()]))
    assert [r.check for r in results] == ["column_exists", "id_present"]
    assert not find(results, "id_present").passed


@pytest.mark.parametrize("failed,checked,passed", [(1, 1000, True), (2, 1000, False), (0, 0, True),
                                                   (125, 250000, True), (160, 20000, False)])
def test_type_cast_tolerance_is_one_in_a_thousand(failed, checked, passed):
    results = evaluate((col("M", ColumnType.INTEGER),), stats([cstats(nonempty=checked, cast_failed=failed)]))
    result = find(results, "type_cast", "M")
    assert (result.passed, result.checked, result.failed) == (passed, checked, failed)


def test_failure_rate_is_failed_over_checked():
    results = evaluate((col("M", ColumnType.INTEGER),), stats([cstats(nonempty=20000, cast_failed=160)]))
    assert find(results, "type_cast", "M").failure_rate == pytest.approx(0.008)


def test_leading_zeros_fail_on_any_and_only_for_numbers():
    results = evaluate((col("R", ColumnType.INTEGER),), stats([cstats(nonempty=2001, leading_zero=2001)]))
    zeros = find(results, "leading_zeros", "R")
    assert (zeros.passed, zeros.checked, zeros.failed) == (False, 2001, 2001)
    text_results = evaluate((col("R"),), stats([cstats(leading_zero=5)]))
    assert all(r.check != "leading_zeros" for r in text_results)


@pytest.mark.parametrize("checked,ambiguous,passed", [(8640, 8640, False), (100, 99, True), (0, 0, True)])
def test_date_ambiguous_fails_only_when_every_checked_value_is_ambiguous(checked, ambiguous, passed):
    design = (col("D", ColumnType.DATE, fmt="DD/MM/YYYY"),)
    result = find(evaluate(design, stats([cstats(ambiguous_checked=checked, ambiguous=ambiguous)])),
                  "date_ambiguous", "D")
    assert (result.passed, result.checked, result.failed) == (passed, checked, ambiguous)


def test_unambiguous_date_formats_have_no_ambiguity_check():
    results = evaluate((col("D", ColumnType.DATE, fmt="YYYY-MM-DD"),), stats([cstats()]))
    assert all(r.check != "date_ambiguous" for r in results)


def test_not_empty_counts_empty_rows_out_of_all_rows():
    design = (col("Score", ColumnType.INTEGER, empty=False),)
    result = find(evaluate(design, stats([cstats(empty=95, nonempty=8545)], rows=8640)), "not_empty", "Score")
    assert (result.passed, result.checked, result.failed) == (False, 8640, 95)


def test_missing_column_fails_column_exists():
    result = find(evaluate((col("Ghost"),), stats([cstats(present=False, empty=100, nonempty=0)])),
                  "column_exists", "Ghost")
    assert (result.passed, result.checked, result.failed) == (False, 1, 1)


def test_id_checks_report_numbers_and_samples():
    design = (col("Roll", pid=True, empty=False),)
    results = evaluate(design, stats([cstats()], rows=2001, id_full=2001, id_duplicates=1,
                                     samples={"id_unique": [{"source_file": "gv.xlsx", "source_row": 418}]}))
    unique = find(results, "id_unique")
    assert (unique.passed, unique.checked, unique.failed) == (False, 2001, 1)
    assert unique.sample_rows == [{"source_file": "gv.xlsx", "source_row": 418}]
    assert find(results, "id_not_empty").checked == 2001


def test_samples_are_attached_to_their_check():
    design = (col("M", ColumnType.INTEGER),)
    result = find(evaluate(design, stats([cstats(cast_failed=1, samples={"type_cast": S1})])), "type_cast", "M")
    assert result.sample_rows == S1


def test_result_dict_matches_the_api_shape():
    result = find(evaluate((col("M", ColumnType.INTEGER),), stats([cstats(cast_failed=1)])), "type_cast", "M")
    assert result.to_dict() == {"check": "type_cast", "column": "M", "passed": False, "checked": 100,
                                "failed": 1, "failure_rate": 0.01, "sample_rows": []}


# -- decision -----------------------------------------------------------------------------------------

def checks_with(failing: set[str]):
    design = (col("A", ColumnType.INTEGER, empty=False, pid=True),)
    values = dict(present="column_exists" not in failing, cast_failed=5 if "type_cast" in failing else 0,
                  leading_zero=1 if "leading_zeros" in failing else 0, empty=1 if "not_empty" in failing else 0)
    return evaluate(design, stats([cstats(**values)], id_duplicates=1 if "id_unique" in failing else 0))


def test_decision_approved_when_everything_passes():
    assert decide(checks_with(set()), needs_person=False) == "approved"


def test_decision_rejected_when_a_column_exists_nowhere():
    assert decide(checks_with({"column_exists", "type_cast"}), needs_person=False) == "rejected"


@pytest.mark.parametrize("failing", [{"type_cast"}, {"leading_zeros"}, {"not_empty"}, {"id_unique"}])
def test_decision_needs_review_on_any_other_failure(failing):
    assert decide(checks_with(failing), needs_person=False) == "needs_review"


def test_decision_needs_review_when_the_change_needs_a_person():
    assert decide(checks_with(set()), needs_person=True) == "needs_review"


def test_data_checks_vs_judgement_checks():
    assert data_checks_pass(checks_with({"leading_zeros"}))          # judgement: a person may accept it
    assert not data_checks_pass(checks_with({"type_cast"}))           # data: must be fixed
    assert not data_checks_pass(checks_with({"id_unique"}))

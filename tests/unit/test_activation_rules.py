from decimal import Decimal

from app.rules.activation import TotalComparison, verdict


def test_no_lost_rows_and_equal_totals_is_ok():
    result = verdict(0, [TotalComparison("marks", Decimal("1500"), Decimal("1500.0"))])
    assert result.ok and result.problems == []


def test_lost_rows_refuse_with_the_count():
    result = verdict(12, [])
    assert not result.ok and "12 rows" in result.problems[0]


def test_changed_totals_refuse_naming_the_column_and_both_sums():
    result = verdict(0, [TotalComparison("marks", Decimal("1500"), Decimal("1450.5")),
                         TotalComparison("max_marks", Decimal("100"), Decimal("100"))])
    assert not result.ok and len(result.problems) == 1
    assert "marks" in result.problems[0] and "1500" in result.problems[0] and "1450.5" in result.problems[0]


def test_null_totals_compare_equal():
    assert verdict(0, [TotalComparison("marks", None, None)]).ok

import pytest

from app.rules.joins import JoinStats, classify


def stats(**kw):
    base = dict(left_rows=100, right_rows=10, left_nonempty=100, left_matched=100, left_unique=False,
                right_unique=True, double_counts=False)
    return JoinStats(**(base | kw))


@pytest.mark.parametrize("left_unique,right_unique,kind", [(True, True, "one_to_one"), (False, True, "many_to_one"),
                                                         (True, False, "one_to_many"), (False, False, "many_to_many")])
def test_kind_comes_from_the_two_uniqueness_flags(left_unique, right_unique, kind):
    assert classify(stats(left_unique=left_unique, right_unique=right_unique))["kind"] == kind


def test_safe_needs_no_double_counting_and_95_percent_matches():
    assert classify(stats(left_matched=95))["decision"] == "safe"
    assert classify(stats(left_matched=94))["decision"] == "unsafe"
    assert classify(stats(double_counts=True))["decision"] == "unsafe"


def test_match_rate_counts_only_non_empty_left_rows():
    result = classify(stats(left_rows=120, left_nonempty=100, left_matched=100))
    assert result["match_rate"] == 1.0 and result["left_rows"] == 120


def test_no_non_empty_left_values_is_unsafe():
    result = classify(stats(left_nonempty=0, left_matched=0))
    assert (result["match_rate"], result["decision"]) == (0.0, "unsafe")


def test_result_has_exactly_the_api_fields():
    assert set(classify(stats())) == {"left_rows", "right_rows", "left_unique", "right_unique", "match_rate", "kind",
                                      "double_counts", "decision"}

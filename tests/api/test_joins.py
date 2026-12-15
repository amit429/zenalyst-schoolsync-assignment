"""POST /joins/check: decided from the data, never from column names."""
import pytest

from tests.api.conftest import PROBLEM, build, col

STUDENTS = [col("Admission No", "student_id", pid=True), col("Name", "student_name")]
MARKS = [col("Admission No", "student_id", pid=True), col("Subject", "subject", pid=True),
         col("Score", "marks", "integer", empty=True)]


def built(api, raw, tenant, rows, columns, fixes=None):
    dataset = raw.make(tenant, rows)
    res = api.suggest(dataset, columns)
    if res["decision"] == "needs_review":
        res = api.approve(res["suggestion_id"], fixes or [])
    assert build(api, dataset, res["version"])["status"] == "succeeded"
    return dataset, res["version"]


def students(n=10, duplicate=None):
    rows = [{"Admission No": f"SA-{i}", "Name": f"N{i}"} for i in range(n)]
    if duplicate is not None:
        rows.append({"Admission No": f"SA-{duplicate}", "Name": "again"})
    return rows


def marks(ids, subjects=("Maths", "English")):
    return [{"Admission No": f"SA-{i}", "Subject": s, "Score": "50"} for i in ids for s in subjects]


def check(api, left, right):
    side = lambda s: {"dataset": s[0], "column": s[1]} | ({"version": s[2]} if len(s) > 2 else {})
    return api.post("/joins/check", {"left": side(left), "right": side(right)})


def test_marks_to_unique_students_is_a_safe_many_to_one(sr, raw):
    st, _ = built(sr, raw, "sunrise", students(), STUDENTS)
    mk, _ = built(sr, raw, "sunrise", marks(range(10)), MARKS)
    body = check(sr, (mk, "student_id"), (st, "student_id")).json()
    assert body == {"left_rows": 20, "right_rows": 10, "left_unique": False, "right_unique": True,
                    "match_rate": 1.0, "kind": "many_to_one", "double_counts": False, "decision": "safe"}


def test_a_student_listed_twice_would_double_count(gv, raw):
    # Like Green Valley: the row ID is (student, section) so the list is valid, but student_id alone repeats.
    rows = [{"Admission No": f"SA-{i}", "Name": "x", "Section": "A"} for i in range(10)]
    rows.append({"Admission No": "SA-4", "Name": "x", "Section": "C"})
    st, _ = built(gv, raw, "green_valley", rows, [col("Admission No", "student_id", pid=True),
                                                 col("Name", "student_name"), col("Section", "section", pid=True)])
    mk, _ = built(gv, raw, "green_valley", marks(range(10)), MARKS)
    body = check(gv, (mk, "student_id"), (st, "student_id")).json()
    assert (body["right_unique"], body["double_counts"], body["kind"], body["decision"]) == \
        (False, True, "many_to_many", "unsafe")
    assert body["match_rate"] == 1.0   # every mark matches: that's exactly why double counting is dangerous


def test_low_match_rate_is_unsafe(sr, raw):
    st, _ = built(sr, raw, "sunrise", students(9), STUDENTS)          # SA-9 missing from the list
    mk, _ = built(sr, raw, "sunrise", marks(range(10)), MARKS)
    body = check(sr, (mk, "student_id"), (st, "student_id")).json()
    assert body["match_rate"] == pytest.approx(0.9) and body["decision"] == "unsafe"


def test_empty_values_never_match_and_are_left_out_of_the_rate(sr, raw):
    st, _ = built(sr, raw, "sunrise", students(), STUDENTS)
    rows = [{"Admission No": f"SA-{i}", "Code": f"C{i}"} for i in range(10)] + [{"Admission No": "", "Code": "Cx"}]
    left, _ = built(sr, raw, "sunrise", rows, [col("Code", "other", pid=True), col("Admission No", "student_id", empty=True)])
    body = check(sr, (left, "student_id"), (st, "student_id")).json()
    assert (body["left_rows"], body["match_rate"], body["left_unique"]) == (11, 1.0, True)


def test_the_column_name_doesnt_matter_only_the_values(sr, raw):
    st, _ = built(sr, raw, "sunrise", students(), STUDENTS)
    rows = [{"Pupil": f"SA-{i}"} for i in range(10)]   # different source name, same values
    left, _ = built(sr, raw, "sunrise", rows, [col("Pupil", "student_id", pid=True)])
    assert check(sr, (left, "student_id"), (st, "student_id")).json()["kind"] == "one_to_one"


def test_explicit_versions_are_used(sr, raw):
    st, v1 = built(sr, raw, "sunrise", students(), STUDENTS)
    mk, mv = built(sr, raw, "sunrise", marks(range(10)), MARKS)
    assert check(sr, (mk, "student_id", mv), (st, "student_id", v1)).status_code == 200


def test_column_not_in_the_version_is_422(sr, raw):
    st, _ = built(sr, raw, "sunrise", students(), STUDENTS)
    r = check(sr, (st, "marks"), (st, "student_id"))
    assert r.status_code == 422 and r.headers["content-type"].startswith(PROBLEM) and "marks" in r.json()["detail"]


def test_different_types_are_422(sr, raw):
    st, _ = built(sr, raw, "sunrise", students(), STUDENTS)
    mk, _ = built(sr, raw, "sunrise", marks(range(10)), MARKS)
    assert check(sr, (mk, "marks"), (st, "student_name")).status_code == 422   # integer vs text


def test_unknown_meaning_is_422(sr, raw):
    st, _ = built(sr, raw, "sunrise", students(), STUDENTS)
    assert check(sr, (st, "not_a_meaning"), (st, "student_id")).status_code == 422


def test_a_side_without_a_build_is_409(sr, raw):
    st, _ = built(sr, raw, "sunrise", students(), STUDENTS)
    unbuilt = raw.make("sunrise", marks(range(3)))
    sr.suggest(unbuilt, MARKS)
    r = check(sr, (unbuilt, "student_id"), (st, "student_id"))
    assert r.status_code == 409 and r.json()["type"].endswith("not_built")


def test_unknown_dataset_or_version_is_404(sr, raw):
    st, v = built(sr, raw, "sunrise", students(), STUDENTS)
    assert check(sr, ("nope", "student_id"), (st, "student_id")).status_code == 404
    assert check(sr, (st, "student_id", v + 3), (st, "student_id")).status_code == 404


def test_another_tenants_dataset_is_404(gv, sr, raw):
    st, _ = built(sr, raw, "sunrise", students(), STUDENTS)
    assert check(gv, (st, "student_id"), (st, "student_id")).status_code == 404

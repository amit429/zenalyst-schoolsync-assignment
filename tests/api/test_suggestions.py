"""POST /suggestions and GET /suggestions/{id}: validation, every check's decision, versions."""
import pytest

from tests.api.conftest import GV_KEY, PROBLEM, check, col, failing


# -- 422 / 404 ------------------------------------------------------------------------------------------

def post(gv, body):
    return gv.post("/suggestions", body)


@pytest.mark.parametrize("bad_columns", [
    [col("A", "other", "number")],                                         # unknown type
    [col("A", "not_a_meaning")],                                          # unknown meaning
    [col("A", "date", "date")],                                           # date without format
    [col("A", "date", "date", format="YYYY/DD/MM")],                       # unknown format
    [col("A", "subject"), col("A", "exam")],                              # duplicate source_name
    [col("A", "marks"), col("B", "marks")],                               # duplicate meaning
    [],                                                                   # no columns
    [{"source_name": "A", "meaning": "other", "type": "text"}],           # missing fields
    [col("A", "other", can_be_empty="yes")],                              # wrong field type
    [col("", "other")],                                                   # empty name
    [col("x" * 201, "other")],                                            # name too long
])
def test_invalid_suggestions_are_422_problems(gv, raw, bad_columns):
    dataset = raw.make("green_valley", [{"A": "1"}])
    r = post(gv, {"dataset": dataset, "columns": bad_columns})
    assert r.status_code == 422, r.text
    assert r.headers["content-type"].startswith(PROBLEM)


@pytest.mark.parametrize("dataset", ["Exam-Marks", "1abc", "x;drop", "a" * 64, ""])
def test_invalid_dataset_names_are_422(gv, dataset):
    assert post(gv, {"dataset": dataset, "columns": [col("A", "other")]}).status_code == 422


def test_tenant_id_must_match_the_path(gv, raw):
    dataset = raw.make("green_valley", [{"A": "1"}])
    r = post(gv, {"tenant_id": "sunrise", "dataset": dataset, "columns": [col("A", "other")]})
    assert r.status_code == 422 and "tenant_id" in r.json()["detail"]


def test_too_many_columns_is_422_not_a_crash(gv, raw):
    dataset = raw.make("green_valley", [{"A": "1"}])
    columns = [col(f"C{i}", "other") for i in range(101)]
    for i, c in enumerate(columns):  # meanings must be unique; only 19 exist, so this also fails, but on size first
        c["meaning"] = "other"
    r = post(gv, {"dataset": dataset, "columns": columns})
    assert r.status_code == 422 and "100" in r.json()["detail"]


def test_dataset_with_no_rows_is_404(gv):
    r = post(gv, {"dataset": "no_such_table", "columns": [col("A", "other")]})
    assert r.status_code == 404 and r.headers["content-type"].startswith(PROBLEM)


def test_another_tenants_dataset_is_404(gv, raw):
    dataset = raw.make("sunrise", [{"A": "1"}])
    assert post(gv, {"dataset": dataset, "columns": [col("A", "other")]}).status_code == 404


# -- decisions --------------------------------------------------------------------------------------------

def test_clean_suggestion_is_approved_and_saved_as_version_1(gv, raw):
    dataset = raw.make("green_valley", [{"Code": f"S{i}"} for i in range(5)])
    res = gv.suggest(dataset, [col("Code", "student_id", pid=True)])
    assert (res["decision"], res["version"], res["change_type"]) == ("approved", 1, "first_version")
    assert res["dataset"] == dataset and res["suggestion_id"]
    assert all(c["passed"] for c in res["checks"])


def test_leading_zero_ids_typed_as_numbers_need_review(gv, raw):
    rows = [{"Roll_No": f"{n:06d}"} for n in range(1, 21)] + [{"Roll_No": "000003"}]
    res = gv.suggest(raw.make("green_valley", rows), [col("Roll_No", "student_id", "integer", pid=True)])
    assert res["decision"] == "needs_review" and res["version"] is None
    zeros = check(res, "leading_zeros", "Roll_No")
    assert (zeros["passed"], zeros["failed"], zeros["checked"]) == (False, 21, 21)
    dup = check(res, "id_unique")
    assert (dup["failed"], dup["sample_rows"]) == (1, [{"source_file": "test.csv", "source_row": 21}])


def test_one_in_a_thousand_bad_values_passes(gv, raw):
    rows = [{"Code": f"S{i}", "Marks": "x" if i == 3 else str(i)} for i in range(1, 1001)]
    res = gv.suggest(raw.make("green_valley", rows),
                     [col("Code", "student_id", pid=True), col("Marks", "marks", "integer", empty=True)])
    cast = check(res, "type_cast", "Marks")
    assert res["decision"] == "approved" and cast["passed"] and cast["failed"] == 1
    assert cast["failure_rate"] == pytest.approx(0.001)


def test_too_many_bad_values_need_review(gv, raw):
    rows = [{"Code": f"S{i}", "Marks": "AB" if i % 125 == 0 else "50"} for i in range(1, 1001)]
    res = gv.suggest(raw.make("green_valley", rows),
                     [col("Code", "student_id", pid=True), col("Marks", "marks", "integer", empty=True)])
    cast = check(res, "type_cast", "Marks")
    assert res["decision"] == "needs_review"
    assert (cast["passed"], cast["failed"], cast["checked"]) == (False, 8, 1000)
    assert cast["failure_rate"] == pytest.approx(0.008)


def test_ambiguous_dates_and_blank_required_values(sr, raw):
    rows = [{"Id": f"A{i}", "Exam_Date": f"{(i % 12) + 1:02d}/07/2026", "Score": "" if i % 10 == 0 else "50"}
            for i in range(40)]
    res = sr.suggest(raw.make("sunrise", rows), [col("Id", "student_id", pid=True),
                                                 col("Exam_Date", "exam_date", "date", format="DD/MM/YYYY"),
                                                 col("Score", "marks", "integer")])
    assert res["decision"] == "needs_review"
    assert ("date_ambiguous", "Exam_Date") in failing(res)
    assert check(res, "not_empty", "Score")["failed"] == 4


def test_a_column_found_in_no_row_rejects_the_suggestion(gv, raw):
    res = gv.suggest(raw.make("green_valley", [{"A": "1"}]),
                     [col("A", "student_id", pid=True), col("Ghost", "other", empty=True)])
    assert res["decision"] == "rejected" and res["version"] is None
    assert not check(res, "column_exists", "Ghost")["passed"]


def test_no_id_column_needs_review(gv, raw):
    res = gv.suggest(raw.make("green_valley", [{"A": "1"}]), [col("A", "other")])
    assert res["decision"] == "needs_review"
    assert ("id_present", None) in failing(res)


def test_same_design_twice_returns_the_same_version(gv, raw):
    dataset = raw.make("green_valley", [{"Code": "S1"}])
    first = gv.suggest(dataset, [col("Code", "student_id", pid=True)])
    second = gv.suggest(dataset, [col("Code", "student_id", pid=True, confidence=0.1)])
    assert first["version"] == second["version"] == 1
    assert second["change_type"] is None and second["suggestion_id"] != first["suggestion_id"]
    assert len(gv.get(f"/datasets/{dataset}/versions").json()["versions"]) == 1


def test_change_types_across_versions(gv, raw):
    dataset = raw.make("green_valley", [{"Code": f"S{i}", "Marks": str(i), "House": "Red"} for i in range(1, 21)])
    v1 = gv.suggest(dataset, [col("Code", "student_id", pid=True), col("Marks", "marks", "integer")])
    v2 = gv.suggest(dataset, [col("Code", "student_id", pid=True), col("Marks", "marks", "integer"),
                              col("House", "house", empty=True)])
    v3 = gv.suggest(dataset, [col("Code", "student_id", pid=True), col("Marks", "marks", "decimal"),
                              col("House", "house", empty=True)])
    assert [(v["version"], v["change_type"]) for v in (v1, v2, v3)] == \
        [(1, "first_version"), (2, "column_added"), (3, "type_widened")]


def test_a_change_that_needs_a_person_is_not_auto_approved(gv, raw):
    dataset = raw.make("green_valley", [{"Code": "S1", "Name": "A"}])
    gv.suggest(dataset, [col("Code", "student_id", pid=True), col("Name", "student_name")])
    res = gv.suggest(dataset, [col("Code", "student_id", pid=True)])  # drops a required column
    assert (res["decision"], res["change_type"], res["version"]) == ("needs_review", "column_removed", None)


# -- GET /suggestions/{id} ----------------------------------------------------------------------------------

def test_get_returns_the_stored_result(gv, raw):
    res = gv.suggest(raw.make("green_valley", [{"A": "1"}]), [col("A", "student_id", pid=True)])
    assert gv.get(f"/suggestions/{res['suggestion_id']}").json() == res


@pytest.mark.parametrize("sid", ["not-a-uuid", "00000000-0000-0000-0000-000000000000", "1"])
def test_unknown_or_malformed_suggestion_ids_are_404(gv, sid):
    r = gv.get(f"/suggestions/{sid}")
    assert r.status_code == 404 and r.headers["content-type"].startswith(PROBLEM)


def test_another_tenants_suggestion_is_404(gv, sr, raw):
    res = sr.suggest(raw.make("sunrise", [{"Code": "A1"}]), [col("Code", "student_id", pid=True)])
    assert gv.get(f"/suggestions/{res['suggestion_id']}").status_code == 404
    assert gv.post(f"/suggestions/{res['suggestion_id']}/approve", {}).status_code == 404


# -- hostile names ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["marks; DROP TABLE raw_records", "%s", "'); DELETE FROM suggestions; --",
                                  'a"b', "अंक"])
def test_hostile_column_names_are_stored_and_returned_verbatim(gv, raw, test_db_url, name):
    dataset = raw.make("green_valley", [{name: "S1"}, {name: "S2"}])
    res = gv.suggest(dataset, [col(name, "student_id", pid=True)])
    assert res["decision"] == "approved" and check(res, "column_exists", name)["passed"]
    version = gv.get(f"/datasets/{dataset}/versions/1").json()
    assert version["columns"][0]["source_name"] == name
    import psycopg
    with psycopg.connect(test_db_url) as conn:
        assert conn.execute("SELECT to_regclass('raw_records')").fetchone()[0] is not None

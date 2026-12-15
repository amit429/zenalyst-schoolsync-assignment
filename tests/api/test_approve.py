import pytest

"""POST /suggestions/{id}/approve: a person fixes columns; data checks must pass; nothing saved on 409."""
from tests.api.conftest import PROBLEM, check, col


def students(raw):
    rows = [{"Roll_No": f"{n:06d}", "Section": "A"} for n in range(1, 11)] + [{"Roll_No": "000004", "Section": "C"}]
    return raw.make("green_valley", rows)


DESIGN = [col("Roll_No", "student_id", "integer", pid=True), col("Section", "section")]


def test_fixing_type_and_id_approves_and_saves(gv, raw):
    dataset = students(raw)
    res = gv.suggest(dataset, DESIGN)
    assert res["decision"] == "needs_review"
    done = gv.approve(res["suggestion_id"], [{"source_name": "Roll_No", "type": "text"},
                                             {"source_name": "Section", "part_of_id": True}])
    assert (done["decision"], done["version"], done["change_type"]) == ("approved", 1, "first_version")
    saved = gv.get(f"/datasets/{dataset}/versions/1").json()
    roll = next(c for c in saved["columns"] if c["source_name"] == "Roll_No")
    assert roll["type"] == "text" and roll["meaning"] == "student_id"   # only the given fields changed
    assert {c["source_name"] for c in saved["columns"] if c["part_of_id"]} == {"Roll_No", "Section"}
    assert gv.get(f"/suggestions/{res['suggestion_id']}").json() == done


def test_data_checks_still_failing_is_409_with_result_and_saves_nothing(gv, raw):
    dataset = students(raw)
    res = gv.suggest(dataset, DESIGN)
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"columns": [{"source_name": "Roll_No", "type": "text"}]})
    assert r.status_code == 409 and r.headers["content-type"].startswith(PROBLEM)
    body = r.json()
    assert body["type"].endswith("checks_failed") and "id_unique" in body["detail"]
    assert body["result"]["decision"] == "needs_review" and not check(body["result"], "id_unique")["passed"]
    assert gv.get(f"/datasets/{dataset}/versions").json()["versions"] == []
    assert gv.get(f"/suggestions/{res['suggestion_id']}").json() == res   # unchanged


def test_judgement_checks_are_accepted_by_approval(gv, raw):
    dataset = raw.make("green_valley", [{"Id": f"{n:03d}"} for n in range(1, 6)])
    res = gv.suggest(dataset, [col("Id", "student_id", "integer", pid=True)])
    assert check(res, "leading_zeros", "Id")["passed"] is False
    done = gv.approve(res["suggestion_id"])
    assert done["decision"] == "approved" and done["version"] == 1
    assert check(done, "leading_zeros", "Id")["passed"] is False   # still reported, accepted by a person


def test_empty_values_override_fixes_absent_marks(gv, raw):
    rows = [{"Code": f"S{i}", "Marks": "AB" if i % 50 == 0 else "70"} for i in range(1, 201)]
    dataset = raw.make("green_valley", rows)
    res = gv.suggest(dataset, [col("Code", "student_id", pid=True), col("Marks", "marks", "integer", empty=True)])
    done = gv.approve(res["suggestion_id"], [{"source_name": "Marks", "empty_values": ["AB"]}])
    assert done["decision"] == "approved" and check(done, "type_cast", "Marks")["failed"] == 0


def test_change_needing_a_person_is_accepted_on_approval(gv, raw):
    dataset = raw.make("green_valley", [{"Code": "S1", "Name": "A"}])
    gv.suggest(dataset, [col("Code", "student_id", pid=True), col("Name", "student_name")])
    res = gv.suggest(dataset, [col("Code", "student_id", pid=True)])
    done = gv.approve(res["suggestion_id"])
    assert (done["decision"], done["version"], done["change_type"]) == ("approved", 2, "column_removed")


def test_approving_twice_is_409(gv, raw):
    res = gv.suggest(raw.make("green_valley", [{"Id": "001"}]), [col("Id", "student_id", "integer", pid=True)])
    gv.approve(res["suggestion_id"])
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {})
    assert r.status_code == 409 and r.json()["type"].endswith("already_approved")


def test_approving_an_auto_approved_suggestion_is_409(gv, raw):
    res = gv.suggest(raw.make("green_valley", [{"Id": "A"}]), [col("Id", "student_id", pid=True)])
    assert gv.post(f"/suggestions/{res['suggestion_id']}/approve", {}).status_code == 409


def test_approving_a_rejected_suggestion_is_409(gv, raw):
    res = gv.suggest(raw.make("green_valley", [{"Id": "A"}]), [col("Id", "student_id", pid=True),
                                                             col("Ghost", "other", empty=True)])
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {})
    assert r.status_code == 409 and r.json()["type"].endswith("not_reviewable")


def test_override_for_an_unknown_column_is_422(gv, raw):
    res = gv.suggest(raw.make("green_valley", [{"Id": "01"}]), [col("Id", "student_id", "integer", pid=True)])
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"columns": [{"source_name": "Nope", "type": "text"}]})
    assert r.status_code == 422 and "Nope" in r.json()["detail"]


def test_override_that_breaks_the_design_is_422(gv, raw):
    res = gv.suggest(raw.make("green_valley", [{"Id": "01"}]), [col("Id", "student_id", "integer", pid=True)])
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"columns": [{"source_name": "Id", "type": "date"}]})
    assert r.status_code == 422   # a date needs a format


def test_approving_an_identical_design_returns_the_existing_version(gv, raw):
    dataset = raw.make("green_valley", [{"Id": "01"}, {"Id": "02"}])
    first = gv.suggest(dataset, [col("Id", "student_id", "integer", pid=True)])
    gv.approve(first["suggestion_id"])
    again = gv.suggest(dataset, [col("Id", "student_id", "integer", pid=True)])
    # Leading zeros still fail (a person must accept them again), but nothing changed versus version 1...
    assert (again["decision"], again["change_type"]) == ("needs_review", None)
    # ...so approving it returns the existing version instead of creating version 2.
    assert gv.approve(again["suggestion_id"])["version"] == 1
    assert len(gv.get(f"/datasets/{dataset}/versions").json()["versions"]) == 1


def test_approval_without_a_body_is_accepted(gv, raw):
    # Every Approval field is optional in openapi.yaml, so an empty POST is a plain "approve as is".
    res = gv.suggest(raw.make("green_valley", [{"Id": "01"}]), [col("Id", "student_id", "integer", pid=True)])
    r = gv.client.post(f"/v1/tenants/green_valley/suggestions/{res['suggestion_id']}/approve",
                       headers={"X-Api-Key": gv.key})
    assert r.status_code == 200 and r.json()["decision"] == "approved"


@pytest.mark.parametrize("override", [{"meaning": None}, {"type": None}, {"can_be_empty": None},
                                      {"part_of_id": None}, {"empty_values": None}])
def test_null_override_fields_are_422_not_500(gv, raw, override):
    res = gv.suggest(raw.make("green_valley", [{"Id": "01"}]), [col("Id", "student_id", "integer", pid=True)])
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"columns": [{"source_name": "Id", **override}]})
    assert r.status_code == 422, r.text
    assert r.headers["content-type"].startswith(PROBLEM)

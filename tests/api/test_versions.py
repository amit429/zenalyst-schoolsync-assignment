"""GET /datasets/{dataset}/versions and /versions/{n}."""
from tests.api.conftest import PROBLEM, col


def test_versions_are_listed_oldest_first(gv, raw):
    dataset = raw.make("green_valley", [{"Code": "S1", "Marks": "5", "House": "Red"}])
    gv.suggest(dataset, [col("Code", "student_id", pid=True), col("Marks", "marks", "integer")])
    gv.suggest(dataset, [col("Code", "student_id", pid=True), col("Marks", "marks", "integer"),
                         col("House", "house", empty=True)])
    body = gv.get(f"/datasets/{dataset}/versions").json()
    assert body["dataset"] == dataset
    assert [(v["version"], v["change_type"]) for v in body["versions"]] == [(1, "first_version"), (2, "column_added")]
    assert all(v["created_at"] for v in body["versions"])


def test_version_detail_returns_the_design(gv, raw):
    dataset = raw.make("green_valley", [{"Code": "S1", "D": "15/06/2026"}])  # unambiguous: day 15
    columns = [col("Code", "student_id", pid=True), col("D", "date", "date", format="DD/MM/YYYY", empty_values=["-"])]
    gv.suggest(dataset, columns)
    detail = gv.get(f"/datasets/{dataset}/versions/1").json()
    assert (detail["dataset"], detail["version"], detail["change_type"]) == (dataset, 1, "first_version")
    assert detail["columns"] == [{"empty_values": [], **c} for c in columns]   # openapi default filled in
    assert detail["created_at"]


def test_dataset_without_versions_lists_none(gv, raw):
    dataset = raw.make("green_valley", [{"A": "1"}])
    assert gv.get(f"/datasets/{dataset}/versions").json() == {"dataset": dataset, "versions": []}


def test_unknown_version_and_unknown_dataset_are_404(gv, raw):
    dataset = raw.make("green_valley", [{"A": "1"}])
    for path in (f"/datasets/{dataset}/versions/1", "/datasets/no_such/versions", "/datasets/no_such/versions/1"):
        r = gv.get(path)
        assert r.status_code == 404 and r.headers["content-type"].startswith(PROBLEM)


def test_another_tenants_versions_are_404(gv, sr, raw):
    dataset = raw.make("sunrise", [{"Code": "A1"}])
    sr.suggest(dataset, [col("Code", "student_id", pid=True)])
    assert gv.get(f"/datasets/{dataset}/versions").status_code == 404
    assert gv.get(f"/datasets/{dataset}/versions/1").status_code == 404

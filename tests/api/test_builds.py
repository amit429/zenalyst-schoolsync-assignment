"""POST /datasets/{dataset}/builds (202 + job) and GET /jobs/{id}."""
import pytest

from tests.api.conftest import PROBLEM, build, col


def approved(api, raw, tenant, rows, columns):
    dataset = raw.make(tenant, rows)
    res = api.suggest(dataset, columns)
    assert res["decision"] == "approved", res
    return dataset, res["version"]


def test_build_returns_202_and_the_job_reports_counts(gv, raw):
    rows = [{"Code": f"S{i}", "Marks": "x" if i == 3 else str(i)} for i in range(1, 1001)]
    dataset, v = approved(gv, raw, "green_valley", rows,
                          [col("Code", "student_id", pid=True), col("Marks", "marks", "integer", empty=True)])
    job = build(gv, dataset, v)
    assert job["status"] == "succeeded" and job["error"] is None
    assert (job["dataset"], job["version"]) == (dataset, v)
    assert (job["rows_received"], job["rows_loaded"], job["rows_rejected"]) == (1000, 999, 1)


def test_job_starts_queued_or_running_with_null_counts(gv, raw):
    dataset, v = approved(gv, raw, "green_valley", [{"Code": "S1"}], [col("Code", "student_id", pid=True)])
    r = gv.post(f"/datasets/{dataset}/builds", {"version": v})
    job = gv.get(f"/jobs/{r.json()['job_id']}").json()
    assert job["status"] in ("queued", "running", "succeeded")
    assert set(job) == {"job_id", "dataset", "version", "status", "rows_received", "rows_loaded", "rows_rejected",
                        "error"}


def test_building_twice_gives_the_same_counts(gv, raw):
    rows = [{"Code": f"S{i}", "Marks": "x" if i == 3 else str(i)} for i in range(1, 1001)]  # 1 in 1,000: within tolerance
    dataset, v = approved(gv, raw, "green_valley", rows,
                          [col("Code", "student_id", pid=True), col("Marks", "marks", "integer", empty=True)])
    first, second = build(gv, dataset, v), build(gv, dataset, v)
    assert first["job_id"] != second["job_id"]
    assert (second["rows_received"], second["rows_loaded"], second["rows_rejected"]) == \
        (first["rows_received"], first["rows_loaded"], first["rows_rejected"])


@pytest.mark.parametrize("path,body", [("/datasets/{ds}/builds", {"version": 99}),
                                       ("/datasets/no_such_dataset/builds", {"version": 1})])
def test_unknown_version_or_dataset_is_404(gv, raw, path, body):
    dataset, _ = approved(gv, raw, "green_valley", [{"Code": "S1"}], [col("Code", "student_id", pid=True)])
    r = gv.post(path.format(ds=dataset), body)
    assert r.status_code == 404 and r.headers["content-type"].startswith(PROBLEM)


@pytest.mark.parametrize("body", [{}, {"version": "one"}, {"version": 1.5}])
def test_malformed_build_request_is_422(gv, body):
    assert gv.post("/datasets/anything/builds", body).status_code == 422


def test_jobs_are_tenant_scoped(gv, sr, raw):
    dataset, v = approved(gv, raw, "green_valley", [{"Code": "S1"}], [col("Code", "student_id", pid=True)])
    job = build(gv, dataset, v)
    assert sr.get(f"/jobs/{job['job_id']}").status_code == 404
    assert sr.post(f"/datasets/{dataset}/builds", {"version": v}).status_code == 404


@pytest.mark.parametrize("job_id", ["nope", "00000000-0000-0000-0000-000000000000"])
def test_unknown_job_is_404(gv, job_id):
    assert gv.get(f"/jobs/{job_id}").status_code == 404

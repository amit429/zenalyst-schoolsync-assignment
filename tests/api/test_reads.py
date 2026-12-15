"""GET /datasets/{dataset}/rows and /rejected: typed values, keyset paging, version resolution, safety."""
import pytest

from app.rules.cursors import Cursor, encode_cursor
from tests.api.conftest import PROBLEM, build, col


def built(api, raw, tenant, rows, columns):
    dataset = raw.make(tenant, rows)
    res = api.suggest(dataset, columns)
    assert res["decision"] == "approved", res
    job = build(api, dataset, res["version"])
    assert job["status"] == "succeeded", job
    return dataset, res["version"]


def all_pages(api, path, params=None, key="rows", limit=1000):
    out, cursor, pages = [], None, 0
    while True:
        query = dict(params or {}, limit=limit) | ({"cursor": cursor} if cursor else {})
        r = api.get(path, params=query)
        assert r.status_code == 200, r.text
        body = r.json()
        out += body[key]
        pages += 1
        cursor = body["next_cursor"]
        if not cursor:
            return out, pages


ATTENDANCE = [col("Admission No", "student_id", pid=True), col("Att_Date", "date", "date", format="DD-MM-YYYY", pid=True),
              col("Present?", "attendance_status", "boolean")]


def attendance_rows(n=10):
    return [{"Admission No": f"SA-{1000 + i}", "Att_Date": "15-06-2026", "Present?": "Y" if i % 3 else "N"}
            for i in range(1, n + 1)]


def test_rows_are_typed_named_by_meaning_and_paged(sr, raw):
    dataset, v = built(sr, raw, "sunrise", attendance_rows(), ATTENDANCE)
    page = sr.get(f"/datasets/{dataset}/rows", params={"version": v, "limit": 3}).json()
    assert (page["dataset"], page["version"], len(page["rows"])) == (dataset, v, 3)
    assert page["rows"][0] == {"source_file": "test.csv", "source_row": 1, "student_id": "SA-1001",
                               "date": "2026-06-15", "attendance_status": True}
    assert page["next_cursor"]
    nxt = sr.get(f"/datasets/{dataset}/rows", params={"version": v, "limit": 3, "cursor": page["next_cursor"]}).json()
    assert [r["source_row"] for r in nxt["rows"]] == [4, 5, 6]


def test_numbers_are_json_numbers_and_empty_is_null(gv, raw):
    rows = [{"Id": "S1", "M": "78", "D": "78.5"}, {"Id": "S2", "M": "", "D": "100"}]
    dataset, v = built(gv, raw, "green_valley", rows, [col("Id", "student_id", pid=True),
                                                       col("M", "marks", "integer", empty=True),
                                                       col("D", "max_marks", "decimal")])
    first, second = gv.get(f"/datasets/{dataset}/rows", params={"version": v}).json()["rows"]
    assert first["marks"] == 78 and first["max_marks"] == 78.5
    assert second["marks"] is None and second["max_marks"] == 100


def test_paging_through_everything_returns_each_row_once(gv, raw):
    dataset, v = built(gv, raw, "green_valley", [{"Id": f"S{i}"} for i in range(2500)],
                       [col("Id", "student_id", pid=True)])
    rows, pages = all_pages(gv, f"/datasets/{dataset}/rows", {"version": v})
    assert pages == 3 and len(rows) == 2500
    assert [r["source_row"] for r in rows] == list(range(1, 2501))


def test_last_page_has_null_cursor(gv, raw):
    dataset, v = built(gv, raw, "green_valley", [{"Id": "S1"}, {"Id": "S2"}], [col("Id", "student_id", pid=True)])
    body = gv.get(f"/datasets/{dataset}/rows", params={"version": v, "limit": 2}).json()
    assert len(body["rows"]) == 2 and body["next_cursor"] is None


def test_without_a_version_the_highest_built_version_is_read(gv, raw):
    dataset, v1 = built(gv, raw, "green_valley", [{"Id": "S1", "M": "5"}],
                        [col("Id", "student_id", pid=True), col("M", "marks", "integer")])
    v2 = gv.suggest(dataset, [col("Id", "student_id", pid=True), col("M", "marks", "decimal")])["version"]
    assert gv.get(f"/datasets/{dataset}/rows").json()["version"] == v1    # v2 saved but not built yet
    build(gv, dataset, v2)
    assert gv.get(f"/datasets/{dataset}/rows").json()["version"] == v2


def test_version_1_is_still_readable_after_version_2_is_built(gv, raw):
    dataset, v1 = built(gv, raw, "green_valley", [{"Id": "S1", "M": "5"}],
                        [col("Id", "student_id", pid=True), col("M", "marks", "integer")])
    v2 = gv.suggest(dataset, [col("Id", "student_id", pid=True), col("M", "marks", "decimal")])["version"]
    build(gv, dataset, v2)
    assert gv.get(f"/datasets/{dataset}/rows", params={"version": v1}).json()["rows"][0]["marks"] == 5


def test_unbuilt_version_is_409_not_built(gv, raw):
    dataset = raw.make("green_valley", [{"Id": "A"}])
    v = gv.suggest(dataset, [col("Id", "student_id", pid=True)])["version"]
    for params in ({"version": v}, {}):
        r = gv.get(f"/datasets/{dataset}/rows", params=params)
        assert r.status_code == 409 and r.json()["type"].endswith("not_built")
    r = gv.get(f"/datasets/{dataset}/rejected", params={"version": v})
    assert r.status_code == 409 and r.json()["type"].endswith("not_built")


def test_unknown_dataset_or_version_is_404(gv, raw):
    dataset, v = built(gv, raw, "green_valley", [{"Id": "S1"}], [col("Id", "student_id", pid=True)])
    for path, params in ((f"/datasets/{dataset}/rows", {"version": v + 5}), ("/datasets/nope/rows", {}),
                         (f"/datasets/{dataset}/rejected", {"version": v + 5}), ("/datasets/nope/rejected", {"version": 1})):
        r = gv.get(path, params=params)
        assert r.status_code == 404 and r.headers["content-type"].startswith(PROBLEM)


@pytest.mark.parametrize("limit", [0, -1, 1001, "many"])
def test_limit_outside_1_to_1000_is_422(gv, raw, limit):
    dataset, v = built(gv, raw, "green_valley", [{"Id": "S1"}], [col("Id", "student_id", pid=True)])
    assert gv.get(f"/datasets/{dataset}/rows", params={"version": v, "limit": limit}).status_code == 422


def test_garbage_cursor_is_422(gv, raw):
    dataset, v = built(gv, raw, "green_valley", [{"Id": "S1"}], [col("Id", "student_id", pid=True)])
    r = gv.get(f"/datasets/{dataset}/rows", params={"version": v, "cursor": "garbage"})
    assert r.status_code == 422 and r.json()["type"].endswith("invalid_cursor")


def test_cursor_pointing_at_another_tenants_build_is_422(gv, sr, raw):
    sr_dataset, sr_v = built(sr, raw, "sunrise", attendance_rows(), ATTENDANCE)
    sr_cursor = sr.get(f"/datasets/{sr_dataset}/rows", params={"version": sr_v, "limit": 1}).json()["next_cursor"]
    dataset, v = built(gv, raw, "green_valley", [{"Id": "S1"}], [col("Id", "student_id", pid=True)])
    r = gv.get(f"/datasets/{dataset}/rows", params={"version": v, "cursor": sr_cursor})
    assert r.status_code == 422
    forged = encode_cursor(Cursor(v, 999_999_999, "test.csv", 0, 0))
    assert gv.get(f"/datasets/{dataset}/rows", params={"version": v, "cursor": forged}).status_code == 422


def test_cursor_for_another_version_than_requested_is_422(gv, raw):
    dataset, v1 = built(gv, raw, "green_valley", [{"Id": f"S{i}", "M": "1"} for i in range(5)],
                        [col("Id", "student_id", pid=True), col("M", "marks", "integer")])
    v2 = gv.suggest(dataset, [col("Id", "student_id", pid=True), col("M", "marks", "decimal")])["version"]
    build(gv, dataset, v2)
    cursor = gv.get(f"/datasets/{dataset}/rows", params={"version": v1, "limit": 2}).json()["next_cursor"]
    assert gv.get(f"/datasets/{dataset}/rows", params={"version": v2, "cursor": cursor}).status_code == 422
    # without an explicit version the cursor's own version is used
    assert gv.get(f"/datasets/{dataset}/rows", params={"cursor": cursor}).json()["version"] == v1


def test_paging_continues_on_the_same_build_across_a_rebuild(gv, raw):
    dataset, v = built(gv, raw, "green_valley", [{"Id": f"S{i}"} for i in range(1, 11)],
                       [col("Id", "student_id", pid=True)])
    first = gv.get(f"/datasets/{dataset}/rows", params={"version": v, "limit": 4}).json()
    raw.add("green_valley", dataset, [("late.csv", 1, {"Id": "S99"})])   # new rows arrive...
    build(gv, dataset, v)                                                # ...and the version is rebuilt
    rest, _ = all_pages(gv, f"/datasets/{dataset}/rows", {"version": v, "cursor": first["next_cursor"]})
    assert len(first["rows"]) + len(rest) == 10     # the listing stays on the build it started on
    assert len(all_pages(gv, f"/datasets/{dataset}/rows", {"version": v})[0]) == 11   # a fresh listing sees it


def test_rejected_values_are_listed_in_order_and_paged(gv, raw, test_db_url, app):
    from tests.support.registry import col as rcol, save_version
    rows = [("b.csv", 1, {"Id": "S1", "M": "x", "D": "bad"}), ("a.csv", 2, {"Id": "S2", "M": "5", "D": "1"}),
            ("a.csv", 1, {"Id": "S2", "M": "6", "D": "1"}), ("a.csv", 3, {"Id": "", "M": "7", "D": "1"})]
    dataset = raw.make("green_valley", rows)
    # Saved directly: this design deliberately has too many bad values to pass the checks.
    from app.tenants import Tenant
    v = save_version(app.state.pool, Tenant("green_valley"), dataset,
                     [rcol("Id", "student_id", empty=False, pid=True), rcol("M", "marks", "integer"),
                      rcol("D", "max_marks", "decimal")])
    job = build(gv, dataset, v)
    assert (job["rows_received"], job["rows_loaded"], job["rows_rejected"]) == (4, 1, 3)
    items, _ = all_pages(gv, f"/datasets/{dataset}/rejected", {"version": v}, key="items", limit=1)
    assert items == [
        {"source_file": "a.csv", "source_row": 2, "column": None, "value": None, "reason": "duplicate_id"},
        {"source_file": "a.csv", "source_row": 3, "column": "Id", "value": "", "reason": "empty_not_allowed"},
        {"source_file": "b.csv", "source_row": 1, "column": "D", "value": "bad", "reason": "cannot_convert"},
        {"source_file": "b.csv", "source_row": 1, "column": "M", "value": "x", "reason": "cannot_convert"},
    ]


def test_rejected_needs_a_version(gv, raw):
    dataset, _ = built(gv, raw, "green_valley", [{"Id": "S1"}], [col("Id", "student_id", pid=True)])
    assert gv.get(f"/datasets/{dataset}/rejected").status_code == 422


def test_reads_are_tenant_scoped(gv, sr, raw):
    dataset, v = built(sr, raw, "sunrise", attendance_rows(), ATTENDANCE)
    assert gv.get(f"/datasets/{dataset}/rows", params={"version": v}).status_code == 404
    assert gv.get(f"/datasets/{dataset}/rejected", params={"version": v}).status_code == 404


def _cursor_then_rebuild(gv, raw):
    dataset, v = built(gv, raw, "green_valley", [{"Id": f"S{i}"} for i in range(1, 11)],
                       [col("Id", "student_id", pid=True)])
    first = gv.get(f"/datasets/{dataset}/rows", params={"version": v, "limit": 4}).json()
    build(gv, dataset, v)
    return dataset, v, first


def test_cursor_into_a_cleaned_up_build_continues_on_the_current_build(gv, raw, app):
    from app.services import builds
    dataset, v, first = _cursor_then_rebuild(gv, raw)
    builds.cleanup(app.state.pool, grace_seconds=0)           # the old build's table is gone now
    rest, _ = all_pages(gv, f"/datasets/{dataset}/rows", {"version": v, "cursor": first["next_cursor"]})
    assert [r["source_row"] for r in first["rows"] + rest] == list(range(1, 11))


def test_table_vanishing_mid_read_falls_back_instead_of_failing(gv, raw, test_db_url):
    import psycopg

    from app.db.build_sql import clean_table
    from app.rules.cursors import decode_cursor
    dataset, v, first = _cursor_then_rebuild(gv, raw)
    old_build = decode_cursor(first["next_cursor"]).build_no
    with psycopg.connect(test_db_url, autocommit=True) as conn:   # dropped, but not yet marked cleaned
        conn.execute(psycopg.sql.SQL("DROP TABLE {}").format(clean_table(old_build)))
    rest, _ = all_pages(gv, f"/datasets/{dataset}/rows", {"version": v, "cursor": first["next_cursor"]})
    assert [r["source_row"] for r in first["rows"] + rest] == list(range(1, 11))

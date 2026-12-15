"""Building clean tables: every raw row is loaded or rejected, typed values, rebuilds, side-by-side versions."""
import datetime
import time
from decimal import Decimal

import psycopg
import pytest
from psycopg import sql

from app.db import build_sql, jobs_repo
from app.db.names import clean_table
from app.db.tenancy import tenant_transaction, worker_transaction
from app.services import builds
from app.tenants import Tenant
from tests.support.raw import insert_raw, make_dataset, new_dataset_name
from tests.support.registry import col, save_version

GV, SR = Tenant("green_valley"), Tenant("sunrise")


def build(pool, tenant, dataset, version):
    job = builds.enqueue_build(pool, tenant, dataset, version)
    counts = builds.run_build(pool, job)
    with tenant_transaction(pool, tenant.id) as conn:
        return jobs_repo.get(conn, tenant, job.job_id), counts


def clean_rows(pool, build_no):
    with pool.connection() as conn:
        query = sql.SQL("SELECT * FROM {} ORDER BY source_file, source_row, raw_id").format(
            clean_table(build_no))
        return conn.cursor(row_factory=psycopg.rows.dict_row).execute(query).fetchall()


def rejected(pool, tenant, build_no):
    with tenant_transaction(pool, tenant.id) as conn:
        return conn.execute("SELECT source_row, column_name, value, reason FROM rejected_values WHERE build_no = %s "
                            "ORDER BY source_file, source_row, raw_id, column_name NULLS FIRST", (build_no,)).fetchall()


def table_exists(pool, build_no) -> bool:
    with pool.connection() as conn:
        return conn.execute("SELECT to_regclass(%s)", (f"clean.b_{build_no}",)).fetchone()[0] is not None


def dataset_with(pool, tenant, rows, columns):
    with pool.connection() as conn:
        dataset = make_dataset(conn, tenant.id, rows)
    return dataset, save_version(pool, tenant, dataset, columns)


ALL_TYPES = [col("Id", "student_id", empty=False, pid=True), col("N", "marks", "integer"),
             col("D", "max_marks", "decimal"), col("When", "date", "date", format="DD/MM/YYYY"),
             col("P", "attendance_status", "boolean"), col("Note", "remarks", empty_values=["-"])]


def test_values_are_typed_and_every_row_is_counted(pool):
    rows = [{"Id": " S1 ", "N": "0078", "D": "78.5", "When": "15/06/2026", "P": "Y", "Note": " ok "},
            {"Id": "S2", "N": "", "D": ".5", "When": "29/02/2024", "P": "no", "Note": "-"}]
    dataset, v = dataset_with(pool, GV, rows, ALL_TYPES)
    job, counts = build(pool, GV, dataset, v)
    assert job.status == "succeeded" and (job.rows_received, job.rows_loaded, job.rows_rejected) == (2, 2, 0)
    first, second = clean_rows(pool, job.build_no)
    assert {k: first[k] for k in ("student_id", "marks", "max_marks", "date", "attendance_status", "remarks")} == {
        "student_id": "S1", "marks": 78, "max_marks": Decimal("78.5"), "date": datetime.date(2026, 6, 15),
        "attendance_status": True, "remarks": "ok"}
    assert (second["marks"], second["remarks"], second["attendance_status"]) == (None, None, False)  # empty -> NULL


def test_bad_values_reject_their_row_and_are_each_recorded(pool):
    rows = [{"Id": "S1", "N": "x", "D": "1.5", "When": "31/02/2026", "P": "Y", "Note": ""},   # two bad values
            {"Id": "", "N": "5", "D": "1", "When": "15/06/2026", "P": "Y"},                     # empty ID
            {"Id": "S3", "N": "7", "D": "2", "When": "15/06/2026", "P": "maybe"}]
    dataset, v = dataset_with(pool, GV, rows, ALL_TYPES)
    job, _ = build(pool, GV, dataset, v)
    assert (job.rows_received, job.rows_loaded, job.rows_rejected) == (3, 0, 3)
    assert rejected(pool, GV, job.build_no) == [
        (1, "N", "x", "cannot_convert"), (1, "When", "31/02/2026", "cannot_convert"),
        (2, "Id", "", "empty_not_allowed"),
        (3, "P", "maybe", "cannot_convert"),
    ]


def test_missing_required_value_is_empty_not_allowed_with_null_value(pool):
    dataset, v = dataset_with(pool, GV, [{"Id": "S1"}, {"Other": "x"}], [col("Id", "student_id", empty=False, pid=True)])
    job, _ = build(pool, GV, dataset, v)
    assert rejected(pool, GV, job.build_no) == [(2, "Id", None, "empty_not_allowed")]


def test_duplicate_id_keeps_the_lowest_row(pool):
    rows = [("b.csv", 1, {"Id": "S1", "N": "1"}), ("a.csv", 9, {"Id": "S1", "N": "2"}), ("a.csv", 2, {"Id": " S1", "N": "x"})]
    with pool.connection() as conn:
        dataset = new_dataset_name()
        insert_raw(conn, GV.id, dataset, rows)
    v = save_version(pool, GV, dataset, [col("Id", "student_id", empty=False, pid=True), col("N", "marks", "integer")])
    job, _ = build(pool, GV, dataset, v)
    # a.csv row 2 has a bad value, so it isn't a candidate: a.csv row 9 is the lowest good row and keeps the ID.
    assert [(r["source_file"], r["source_row"]) for r in clean_rows(pool, job.build_no)] == [("a.csv", 9)]
    with tenant_transaction(pool, GV.id) as conn:
        got = conn.execute("SELECT source_file, source_row, column_name, value, reason FROM rejected_values "
                           "WHERE build_no = %s ORDER BY source_file, source_row", (job.build_no,)).fetchall()
    assert got == [("a.csv", 2, "N", "x", "cannot_convert"), ("b.csv", 1, None, None, "duplicate_id")]
    assert (job.rows_received, job.rows_loaded, job.rows_rejected) == (3, 1, 2)


def test_a_file_repeating_a_row_number_still_builds(pool):
    rows = [("test.csv", 1, {"Id": "S1"}), ("test.csv", 1, {"Id": "S2"})]
    with pool.connection() as conn:
        dataset = new_dataset_name()
        insert_raw(conn, GV.id, dataset, rows)
    v = save_version(pool, GV, dataset, [col("Id", "student_id", empty=False, pid=True)])
    job, _ = build(pool, GV, dataset, v)
    assert job.status == "succeeded" and job.rows_loaded == 2


def test_columns_found_in_no_row_still_build_as_empty(pool):
    dataset, v = dataset_with(pool, GV, [{"Id": "S1"}], [col("Id", "student_id", pid=True), col("Ghost", "remarks")])
    job, _ = build(pool, GV, dataset, v)
    assert job.rows_loaded == 1 and clean_rows(pool, job.build_no)[0]["remarks"] is None


def test_building_twice_replaces_instead_of_duplicating(pool):
    rows = [{"Id": f"S{i}", "N": "x" if i == 3 else str(i)} for i in range(1, 11)]
    dataset, v = dataset_with(pool, GV, rows, [col("Id", "student_id", pid=True), col("N", "marks", "integer")])
    first, _ = build(pool, GV, dataset, v)
    second, _ = build(pool, GV, dataset, v)
    assert (second.rows_received, second.rows_loaded, second.rows_rejected) == (10, 9, 1)
    assert second.build_no > first.build_no
    with tenant_transaction(pool, GV.id) as conn:
        assert builds.current_build_no(conn, GV, dataset, v) == second.build_no
        assert jobs_repo.get(conn, GV, first.job_id).superseded_at is not None
    assert len(clean_rows(pool, second.build_no)) == 9
    assert len(rejected(pool, GV, second.build_no)) == 1


def test_versions_exist_side_by_side(pool):
    dataset, v1 = dataset_with(pool, GV, [{"Id": "S1", "N": "5"}], [col("Id", "student_id", pid=True),
                                                                    col("N", "marks", "integer")])
    v2 = save_version(pool, GV, dataset, [col("Id", "student_id", pid=True), col("N", "marks", "decimal")])
    one, _ = build(pool, GV, dataset, v1)
    two, _ = build(pool, GV, dataset, v2)
    with tenant_transaction(pool, GV.id) as conn:
        assert builds.current_build_no(conn, GV, dataset, v1) == one.build_no
        assert builds.current_build_no(conn, GV, dataset, v2) == two.build_no
    assert clean_rows(pool, one.build_no)[0]["marks"] == 5 and clean_rows(pool, two.build_no)[0]["marks"] == Decimal(5)


def test_an_older_build_finishing_later_never_moves_the_pointer_back(pool):
    dataset, v = dataset_with(pool, GV, [{"Id": "S1"}], [col("Id", "student_id", pid=True)])
    older = builds.enqueue_build(pool, GV, dataset, v)
    newer = builds.enqueue_build(pool, GV, dataset, v)
    builds.run_build(pool, newer)
    builds.run_build(pool, older)
    with tenant_transaction(pool, GV.id) as conn:
        assert builds.current_build_no(conn, GV, dataset, v) == newer.build_no
        assert jobs_repo.get(conn, GV, older.job_id).superseded_at is not None


def test_a_failed_build_leaves_no_table_and_no_pointer(pool, monkeypatch):
    dataset, v = dataset_with(pool, GV, [{"Id": "S1"}], [col("Id", "student_id", pid=True)])

    def explode(*args, **kwargs):
        raise RuntimeError("disk on fire at row 7 of secret_file.csv")

    monkeypatch.setattr(build_sql, "_finish_table", explode)
    job, counts = build(pool, GV, dataset, v)
    assert counts is None and job.status == "failed"
    assert "secret_file" not in job.error and str(job.job_id) in job.error
    assert not table_exists(pool, job.build_no)
    with tenant_transaction(pool, GV.id) as conn:
        assert builds.current_build_no(conn, GV, dataset, v) is None


def test_another_tenants_rows_are_never_built(pool):
    with pool.connection() as conn:
        dataset = make_dataset(conn, GV.id, [{"Id": "S1"}])
        insert_raw(conn, SR.id, dataset, [("x.csv", 1, {"Id": "S9"})])
    v = save_version(pool, GV, dataset, [col("Id", "student_id", pid=True)])
    job, _ = build(pool, GV, dataset, v)
    assert job.rows_received == 1


@pytest.mark.parametrize("name", ["marks; DROP TABLE raw_records", "%s", 'a"b', "x" * 200])
def test_hostile_column_names_build_safely(pool, name):
    dataset, v = dataset_with(pool, GV, [{name: "5"}, {name: "x"}], [col(name, "marks", "integer")])
    job, _ = build(pool, GV, dataset, v)
    assert (job.rows_loaded, job.rows_rejected) == (1, 1)
    assert rejected(pool, GV, job.build_no) == [(2, name, "x", "cannot_convert")]
    with pool.connection() as conn:
        assert conn.execute("SELECT to_regclass('raw_records')").fetchone()[0] is not None


def test_enqueue_checks_dataset_and_version_exist(pool):
    from app.errors import NotFound
    dataset, v = dataset_with(pool, GV, [{"Id": "S1"}], [col("Id", "student_id", pid=True)])
    with pytest.raises(NotFound):
        builds.enqueue_build(pool, GV, dataset, v + 1)
    with pytest.raises(NotFound):
        builds.enqueue_build(pool, GV, "no_such_dataset", 1)
    with pytest.raises(NotFound):
        builds.enqueue_build(pool, SR, dataset, v)   # another tenant's dataset


def test_a_quarter_million_rows_build_well_under_a_minute(pool):
    with pool.connection() as conn:
        dataset = new_dataset_name("big")
        conn.execute(
            "INSERT INTO raw_records (tenant_id, dataset, source_file, source_row, row_data) "
            "SELECT 'green_valley', %s, 'big.csv', n, jsonb_build_object('Roll_No', lpad((n %% 2000)::text, 6, '0'), "
            "'Date', CASE WHEN n %% 2000 = 7 THEN '2026-06-29' ELSE to_char(date '2026-06-15' + (n / 2000), "
            "'DD/MM/YYYY') END, 'Status', 'P') FROM generate_series(1, 250000) n", (dataset,))
    v = save_version(pool, GV, dataset, [col("Roll_No", "student_id", empty=False, pid=True),
                                         col("Date", "date", "date", empty=False, pid=True, format="DD/MM/YYYY"),
                                         col("Status", "attendance_status", empty=False)])
    started = time.perf_counter()
    job, _ = build(pool, GV, dataset, v)
    elapsed = time.perf_counter() - started
    assert job.status == "succeeded"
    assert job.rows_received == 250000 and job.rows_loaded + job.rows_rejected == 250000 and job.rows_rejected == 125
    assert elapsed < 30, f"build took {elapsed:.1f}s"


def test_job_times_cover_the_whole_build(pool, monkeypatch):
    # finished_at must be the real finish time, not the start of the build's transaction (now()).
    dataset, v = dataset_with(pool, GV, [{"Id": "S1"}], [col("Id", "student_id", pid=True)])
    original = build_sql._finish_table

    def slow_finish(conn, table):
        time.sleep(0.3)
        original(conn, table)

    monkeypatch.setattr(build_sql, "_finish_table", slow_finish)
    job, _ = build(pool, GV, dataset, v)
    with tenant_transaction(pool, GV.id) as conn:
        created, finished = conn.execute("SELECT created_at, finished_at FROM build_jobs WHERE job_id = %s",
                                         (job.job_id,)).fetchone()
    assert (finished - created).total_seconds() >= 0.3

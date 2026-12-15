"""The check query measures each seed trap correctly (rebuilt here as small datasets)."""
import time

import pytest

from app.db.check_sql import run_checks
from app.db.raw_rows import dataset_exists
from app.db.tenancy import set_tenant
from app.rules.model import Column, ColumnType, Meaning
from app.tenants import Tenant
from tests.support.raw import make_dataset, new_dataset_name

GV, SR = Tenant("green_valley"), Tenant("sunrise")


def col(name, typ=ColumnType.TEXT, *, empty=True, pid=False, fmt=None, empty_values=(), meaning=Meaning.OTHER):
    return Column(name, meaning, typ, empty, pid, format=fmt, empty_values=tuple(empty_values))


def measure(pool, tenant, rows, design):
    with pool.connection() as conn, conn.transaction():
        dataset = make_dataset(conn, tenant.id, rows)
        set_tenant(conn, tenant.id)
        return run_checks(conn, tenant, dataset, tuple(design))


def test_dataset_exists_is_per_tenant(pool):
    with pool.connection() as conn:
        name = make_dataset(conn, SR.id, [{"A": "1"}])
        assert dataset_exists(conn, SR, name)
        assert not dataset_exists(conn, GV, name)
        assert not dataset_exists(conn, SR, new_dataset_name())


def test_leading_zeros_and_one_repeated_id(pool):
    rows = [{"Roll_No": f"{n:06d}"} for n in range(1, 6)] + [{"Roll_No": "000003"}]
    stats = measure(pool, GV, rows, [col("Roll_No", ColumnType.INTEGER, empty=False, pid=True)])
    roll = stats.columns[0]
    assert (stats.rows, roll.nonempty, roll.cast_failed, roll.leading_zero) == (6, 6, 0, 6)
    assert (stats.table.id_full, stats.table.id_duplicates) == (6, 1)
    # The second occurrence is the failing row, not the first.
    assert stats.table.samples["id_unique"] == [{"source_file": "test.csv", "source_row": 6}]


def test_a_few_bad_dates_are_counted_with_samples(pool):
    rows = [{"Date": "15/06/2026"}] * 997 + [{"Date": "2026-06-29"}] * 3
    stats = measure(pool, GV, rows, [col("Date", ColumnType.DATE, fmt="DD/MM/YYYY")])
    date = stats.columns[0]
    assert (date.nonempty, date.cast_failed) == (1000, 3)
    assert date.samples["type_cast"] == [{"source_file": "test.csv", "source_row": n} for n in (998, 999, 1000)]


def test_ab_values_fail_as_integers_unless_they_count_as_empty(pool):
    rows = [{"Marks": "AB" if n % 125 == 0 else "50"} for n in range(1, 1001)]  # 8 of 1000
    plain = measure(pool, GV, rows, [col("Marks", ColumnType.INTEGER)]).columns[0]
    assert (plain.nonempty, plain.cast_failed, plain.empty) == (1000, 8, 0)
    fixed = measure(pool, GV, rows, [col("Marks", ColumnType.INTEGER, empty_values=["AB"])]).columns[0]
    assert (fixed.nonempty, fixed.cast_failed, fixed.empty) == (992, 0, 8)


def test_lkg_and_ukg_are_not_integers(pool):
    rows = [{"Std": s} for s in ["LKG", "UKG", "1", "2", "3"]]
    std = measure(pool, SR, rows, [col("Std", ColumnType.INTEGER, pid=True)]).columns[0]
    assert std.cast_failed == 2
    assert std.samples["type_cast"] == [{"source_file": "test.csv", "source_row": 1},
                                        {"source_file": "test.csv", "source_row": 2}]


def test_every_date_ambiguous(pool):
    rows = [{"Exam_Date": f"{d:02d}/07/2026"} for d in range(1, 13)]
    date = measure(pool, SR, rows, [col("Exam_Date", ColumnType.DATE, fmt="DD/MM/YYYY")]).columns[0]
    assert (date.ambiguous_checked, date.ambiguous) == (12, 12)


def test_one_unambiguous_date_breaks_the_tie(pool):
    rows = [{"D": "06/07/2026"}, {"D": "25/07/2026"}]
    date = measure(pool, SR, rows, [col("D", ColumnType.DATE, fmt="DD/MM/YYYY")]).columns[0]
    assert (date.ambiguous_checked, date.ambiguous) == (2, 1)


def test_blanks_in_a_required_column(pool):
    rows = [{"Score": "44"}, {"Score": ""}, {"Score": "  "}, {}, {"Score": "78"}]
    score = measure(pool, SR, rows, [col("Score", ColumnType.INTEGER, empty=False)]).columns[0]
    assert (score.empty, score.nonempty) == (3, 2)
    assert [s["source_row"] for s in score.samples["not_empty"]] == [2, 3, 4]


def test_a_column_missing_from_every_row(pool):
    stats = measure(pool, GV, [{"A": "1"}], [col("A"), col("Ghost")])
    assert stats.columns[0].present and not stats.columns[1].present
    assert stats.columns[1].empty == 1


def test_empty_id_parts_are_counted_and_left_out_of_uniqueness(pool):
    rows = [{"A": "1", "B": "x"}, {"A": "1", "B": ""}, {"A": "", "B": "x"}, {"A": "1", "B": "x"}]
    stats = measure(pool, GV, rows, [col("A", pid=True), col("B", pid=True)])
    assert (stats.table.id_empty, stats.table.id_full, stats.table.id_duplicates) == (2, 2, 1)
    assert [s["source_row"] for s in stats.table.samples["id_not_empty"]] == [2, 3]


def test_ids_are_compared_trimmed(pool):
    stats = measure(pool, GV, [{"A": "7"}, {"A": " 7 "}], [col("A", pid=True)])
    assert stats.table.id_duplicates == 1


def test_samples_are_lowest_first_across_files_and_capped_at_ten(pool):
    rows = [("b.csv", n, {"N": "x"}) for n in range(1, 20)] + [("a.csv", 50, {"N": "x"})]
    sample = measure(pool, GV, rows, [col("N", ColumnType.INTEGER)]).columns[0].samples["type_cast"]
    assert len(sample) == 10
    assert sample[0] == {"source_file": "a.csv", "source_row": 50}
    assert sample[1:] == [{"source_file": "b.csv", "source_row": n} for n in range(1, 10)]


def test_another_tenants_rows_are_never_counted(pool):
    with pool.connection() as conn, conn.transaction():
        name = make_dataset(conn, GV.id, [{"A": "1"}, {"A": "2"}])
        make_dataset_rows_for_other_tenant = [("test.csv", 9, {"A": "x"})]
        from tests.support.raw import insert_raw
        insert_raw(conn, SR.id, name, make_dataset_rows_for_other_tenant)
        set_tenant(conn, GV.id)
        stats = run_checks(conn, GV, name, (col("A", ColumnType.INTEGER),))
    assert (stats.rows, stats.columns[0].cast_failed) == (2, 0)


@pytest.mark.parametrize("name", ["marks; DROP TABLE raw_records", "%s", "a\"b", "x" * 200])
def test_hostile_column_names_are_measured_safely(pool, name):
    stats = measure(pool, GV, [{name: "5"}, {name: "x"}], [col(name, ColumnType.INTEGER, empty_values=["%s"])])
    assert (stats.columns[0].present, stats.columns[0].cast_failed) == (True, 1)
    with pool.connection() as conn:
        assert conn.execute("SELECT to_regclass('raw_records')").fetchone()[0] is not None


def test_a_quarter_million_rows_are_checked_quickly(pool):
    with pool.connection() as conn, conn.transaction():
        name = new_dataset_name("big")
        conn.execute(
            "INSERT INTO raw_records (tenant_id, dataset, source_file, source_row, row_data) "
            "SELECT 'green_valley', %s, 'big.csv', n, jsonb_build_object('Roll_No', lpad((n %% 2000)::text, 6, '0'), "
            "'Date', to_char(date '2026-06-15' + (n / 2000), 'DD/MM/YYYY'), 'Status', 'P') "
            "FROM generate_series(1, 250000) n", (name,))
        set_tenant(conn, GV.id)
        design = (col("Roll_No", pid=True, empty=False), col("Date", ColumnType.DATE, fmt="DD/MM/YYYY", pid=True),
                  col("Status", empty=False))
        started = time.perf_counter()
        stats = run_checks(conn, GV, name, design)
        elapsed = time.perf_counter() - started
    assert stats.rows == 250000 and stats.table.id_duplicates == 0
    assert elapsed < 5, f"checks took {elapsed:.1f}s"

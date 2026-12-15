"""Migration 0002: the build bookkeeping tables are tenant-scoped; clean tables live in their own schema."""
import psycopg
import pytest

from app.db.tenancy import role_bypasses_rls


def test_clean_schema_exists(pool):
    with pool.connection() as conn:
        assert conn.execute("SELECT to_regnamespace('clean')").fetchone()[0] is not None


@pytest.mark.parametrize("table", ["build_jobs", "version_builds", "rejected_values"])
def test_build_tables_have_row_level_security(pool, table):
    with pool.connection() as conn:
        if role_bypasses_rls(conn):
            pytest.skip("role bypasses RLS")
        enabled, forced = conn.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass", (table,)).fetchone()
        assert enabled and forced
        with conn.transaction():
            assert conn.execute(psycopg.sql.SQL("SELECT count(*) FROM {}").format(
                psycopg.sql.Identifier(table))).fetchone()[0] == 0   # no tenant set: nothing visible

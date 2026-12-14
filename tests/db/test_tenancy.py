import psycopg
import pytest

from app.db.tenancy import set_tenant, set_worker_mode


def count_probe(conn) -> int:
    return conn.execute("SELECT count(*) FROM rls_probe").fetchone()[0]


def test_no_tenant_set_sees_nothing(pool, rls_probe_table):
    with pool.connection() as conn, conn.transaction():
        assert count_probe(conn) == 0


def test_tenant_sees_only_its_rows(pool, rls_probe_table):
    with pool.connection() as conn, conn.transaction():
        set_tenant(conn, "green_valley")
        assert conn.execute("SELECT tenant_id, v FROM rls_probe").fetchall() == [("green_valley", 1)]


def test_explicit_where_for_other_tenant_returns_nothing(pool, rls_probe_table):
    with pool.connection() as conn, conn.transaction():
        set_tenant(conn, "green_valley")
        assert conn.execute("SELECT * FROM rls_probe WHERE tenant_id = 'sunrise'").fetchall() == []


def test_insert_for_other_tenant_is_refused(pool, rls_probe_table):
    with pool.connection() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                set_tenant(conn, "green_valley")
                conn.execute("INSERT INTO rls_probe VALUES ('sunrise', 99)")


def test_worker_mode_sees_all_tenants(pool, rls_probe_table):
    with pool.connection() as conn, conn.transaction():
        set_worker_mode(conn)
        assert count_probe(conn) == 2


def test_tenant_setting_does_not_leak_between_transactions(pool, rls_probe_table):
    with pool.connection() as conn:
        with conn.transaction():
            set_tenant(conn, "green_valley")
            assert count_probe(conn) == 1
        with conn.transaction():
            setting = conn.execute("SELECT current_setting('app.tenant_id', true)").fetchone()[0]
            assert setting in (None, "")
            assert count_probe(conn) == 0


def test_tenant_setting_does_not_leak_through_the_pool(pool, rls_probe_table):
    # The pool hands connections back and forth: a later borrower must start with no tenant.
    for _ in range(3):
        with pool.connection() as conn, conn.transaction():
            set_tenant(conn, "green_valley")
    for _ in range(3):
        with pool.connection() as conn, conn.transaction():
            assert count_probe(conn) == 0

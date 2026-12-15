"""The registry tables: versions can never change, and every row is tenant-scoped (RLS)."""
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.db.tenancy import role_bypasses_rls, set_tenant, set_worker_mode


def insert_version(conn, tenant="green_valley", dataset=None):
    dataset = dataset or f"zz_schema_{uuid.uuid4().hex[:8]}"
    sid = uuid.uuid4()
    conn.execute("INSERT INTO suggestions (id, tenant_id, dataset, columns, decision, result) "
                 "VALUES (%s, %s, %s, %s, 'approved', '{}')", (sid, tenant, dataset, Jsonb([])))
    conn.execute("INSERT INTO dataset_versions (tenant_id, dataset, version, columns, design_hash, change_type, "
                 "suggestion_id) VALUES (%s, %s, 1, %s, 'h', 'first_version', %s)", (tenant, dataset, Jsonb([]), sid))
    return dataset


@pytest.mark.parametrize("statement", [
    "UPDATE dataset_versions SET change_type = 'other' WHERE dataset = %s",
    "DELETE FROM dataset_versions WHERE dataset = %s",
])
def test_saved_versions_can_never_change(pool, statement):
    with pool.connection() as conn:
        with conn.transaction():
            set_tenant(conn, "green_valley")
            dataset = insert_version(conn)
        with pytest.raises(psycopg.errors.RaiseException, match="immutable"):
            with conn.transaction():
                set_tenant(conn, "green_valley")
                conn.execute(statement, (dataset,))


def test_versions_cannot_be_truncated(pool):
    with pool.connection() as conn, pytest.raises(psycopg.errors.RaiseException, match="immutable"):
        with conn.transaction():
            conn.execute("TRUNCATE dataset_versions CASCADE")  # CASCADE gets past FK checks to our trigger


def test_registry_rows_are_tenant_scoped(pool):
    with pool.connection() as conn:
        if role_bypasses_rls(conn):
            pytest.skip("role bypasses RLS")
        with conn.transaction():
            set_tenant(conn, "green_valley")
            dataset = insert_version(conn)
        with conn.transaction():
            set_tenant(conn, "sunrise")
            assert conn.execute("SELECT count(*) FROM dataset_versions WHERE dataset = %s", (dataset,)).fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM suggestions WHERE dataset = %s", (dataset,)).fetchone()[0] == 0
        with conn.transaction():
            set_worker_mode(conn)
            assert conn.execute("SELECT count(*) FROM dataset_versions WHERE dataset = %s", (dataset,)).fetchone()[0] == 1


def test_a_tenant_cannot_write_rows_for_another(pool):
    with pool.connection() as conn:
        if role_bypasses_rls(conn):
            pytest.skip("role bypasses RLS")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                set_tenant(conn, "green_valley")
                insert_version(conn, tenant="sunrise")

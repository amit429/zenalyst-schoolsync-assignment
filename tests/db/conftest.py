import psycopg
import pytest

from app.config import Settings
from app.db.pool import create_pool
from app.db.tenancy import role_bypasses_rls, set_worker_mode
from migrations.rls import tenant_rls_statements
from tests.support.db import prepare_test_database, test_database_url


@pytest.fixture(scope="session")
def test_db_url() -> str:
    url = test_database_url()
    prepare_test_database(url)
    return url


@pytest.fixture(scope="session")
def pool(test_db_url):
    pool = create_pool(Settings(database_url=test_db_url, _env_file=None))
    pool.open(wait=True, timeout=10)
    yield pool
    pool.close()


@pytest.fixture
def rls_probe_table(test_db_url):
    """A throwaway table with the same tenant policy our real tables get, one row per tenant."""
    with psycopg.connect(test_db_url, autocommit=True) as conn:
        if role_bypasses_rls(conn):
            pytest.skip("the test database role is a superuser or has BYPASSRLS, so RLS cannot be observed")
        conn.execute("DROP TABLE IF EXISTS rls_probe")
        conn.execute("CREATE TABLE rls_probe (tenant_id text NOT NULL, v int NOT NULL)")
        for statement in tenant_rls_statements("rls_probe"):
            conn.execute(statement)
        with conn.transaction():
            set_worker_mode(conn)
            conn.execute("INSERT INTO rls_probe VALUES ('green_valley', 1), ('sunrise', 2)")
    yield "rls_probe"
    with psycopg.connect(test_db_url, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS rls_probe")

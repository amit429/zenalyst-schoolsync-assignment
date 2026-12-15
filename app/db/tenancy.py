"""Tell PostgreSQL which tenant the current transaction belongs to.

Row-level security policies (migrations/rls.py) compare each row's tenant_id with
`app.tenant_id`. Settings are transaction-local (set_config(..., true)), so they vanish at commit
or rollback and can never leak to the next user of a pooled connection.
"""
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg_pool import ConnectionPool


def set_tenant(conn: psycopg.Connection, tenant_id: str) -> None:
    conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))


def set_worker_mode(conn: psycopg.Connection) -> None:
    """Let this transaction see every tenant's rows. Only the build worker uses this (claiming jobs,
    cleanup); request handling never does."""
    conn.execute("SELECT set_config('app.worker', 'on', true)")


def role_bypasses_rls(conn: psycopg.Connection) -> bool:
    """Superusers and BYPASSRLS roles ignore row-level security even when it is forced."""
    row = conn.execute(
        "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    return bool(row and row[0])


@contextmanager
def tenant_transaction(pool: ConnectionPool, tenant_id: str) -> Iterator[psycopg.Connection]:
    """One transaction scoped to a tenant. Used by the request dependency and by services that manage
    their own transaction (e.g. enqueueing a build, so the worker is woken only after commit)."""
    with pool.connection() as conn, conn.transaction():
        set_tenant(conn, tenant_id)
        yield conn


@contextmanager
def worker_transaction(pool: ConnectionPool) -> Iterator[psycopg.Connection]:
    """One transaction that sees every tenant: only for the build worker (claiming jobs, cleanup)."""
    with pool.connection() as conn, conn.transaction():
        set_worker_mode(conn)
        yield conn

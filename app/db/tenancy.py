"""Tell PostgreSQL which tenant the current transaction belongs to.

Row-level security policies (migrations/rls.py) compare each row's tenant_id with
`app.tenant_id`. Settings are transaction-local (set_config(..., true)), so they vanish at commit
or rollback and can never leak to the next user of a pooled connection.
"""
import psycopg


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

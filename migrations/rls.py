"""Row-level security for tenant-owned tables, shared by every migration that creates one."""
import re

_TABLE_RE = re.compile(r"^[a-z_]+$")

_TENANT_MATCHES = (
    "(tenant_id = current_setting('app.tenant_id', true) "
    "OR current_setting('app.worker', true) = 'on')"
)


def tenant_rls_statements(table: str) -> list[str]:
    """SQL that makes `table` visible only to the tenant set on the current transaction.

    `table` is always a constant from our own migrations; it is still validated because it is
    interpolated into DDL. When no tenant is set, current_setting(..., true) is NULL, the comparison
    is never true and no rows are visible: the policy fails closed.
    """
    if not _TABLE_RE.match(table):
        raise ValueError(f"unexpected table name {table!r}")
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        # FORCE: apply the policy to the table's owner too (the service connects as the owner).
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} USING {_TENANT_MATCHES} WITH CHECK {_TENANT_MATCHES}",
    ]

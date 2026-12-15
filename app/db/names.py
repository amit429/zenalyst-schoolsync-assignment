"""Names of objects the service creates at runtime. None is ever built from client-supplied text:
clean tables are numbered, stable views use our validated tenant id and the pattern-checked dataset name."""
from psycopg import sql


def clean_table(build_no: int) -> sql.Composable:
    """clean.b_<n>: one table per build."""
    return sql.Identifier("clean", f"b_{int(build_no)}")


def tenant_schema(tenant_id: str) -> sql.Composable:
    """t_<tenant>: holds the tenant's stable read views. Prefixed so no tenant id can collide with our
    own schemas (public, clean). Tenant ids are validated at startup (app/tenants.py)."""
    return sql.Identifier(f"t_{tenant_id}")


def stable_view(tenant_id: str, dataset: str) -> sql.Composable:
    """t_<tenant>.<dataset>: always shows the dataset's active version (bonus)."""
    return sql.Identifier(f"t_{tenant_id}", dataset)

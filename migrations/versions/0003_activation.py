"""Bonus: which version of each dataset readers see by default, with a history for rollback.

Revision ID: 0003_activation
Revises: 0002_builds

The stable views themselves (t_<tenant>.<dataset>) are created at activation time.
"""
from alembic import op

from migrations.rls import tenant_rls_statements

revision = "0003_activation"
down_revision = "0002_builds"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE active_versions (
            tenant_id   TEXT NOT NULL,
            dataset     TEXT NOT NULL,
            version     INTEGER NOT NULL,
            history     INTEGER[] NOT NULL DEFAULT '{}',   -- previously active versions, most recent last
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, dataset),
            FOREIGN KEY (tenant_id, dataset, version) REFERENCES dataset_versions (tenant_id, dataset, version)
        )
    """)
    for statement in tenant_rls_statements("active_versions"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE active_versions")
    # Stable views live in t_<tenant> schemas created at runtime; drop them with their schemas.
    op.execute("""
        DO $$ DECLARE s text; BEGIN
            FOR s IN SELECT nspname FROM pg_namespace WHERE nspname LIKE 't\\_%' LOOP
                EXECUTE format('DROP SCHEMA %I CASCADE', s);
            END LOOP;
        END $$
    """)

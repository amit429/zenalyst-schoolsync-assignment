"""Registry: suggestions and immutable dataset versions.

Revision ID: 0001_registry
Revises:
"""
from alembic import op

from migrations.rls import tenant_rls_statements

revision = "0001_registry"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE suggestions (
            id           UUID PRIMARY KEY,                 -- random: unguessable, reveals nothing
            tenant_id    TEXT NOT NULL,
            dataset      TEXT NOT NULL,
            columns      JSONB NOT NULL,                   -- the design as currently stored (after approval merge)
            decision     TEXT NOT NULL CHECK (decision IN ('approved', 'needs_review', 'rejected')),
            result       JSONB NOT NULL,                   -- latest SuggestionResult as returned by the API
            version      INTEGER,                          -- the saved version, once approved
            approved_by  TEXT,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX suggestions_tenant_dataset_idx ON suggestions (tenant_id, dataset)")

    op.execute("""
        CREATE TABLE dataset_versions (
            tenant_id      TEXT NOT NULL,
            dataset        TEXT NOT NULL,
            version        INTEGER NOT NULL CHECK (version >= 1),
            columns        JSONB NOT NULL,                 -- full design snapshot (GET /versions/{n})
            design_hash    TEXT NOT NULL,                  -- sha256 of the normalised design (rules/versions.py)
            change_type    TEXT NOT NULL CHECK (change_type IN ('first_version', 'column_added', 'column_removed',
                                                               'column_renamed', 'type_widened', 'other')),
            suggestion_id  UUID NOT NULL REFERENCES suggestions (id),
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, dataset, version)
        )
    """)

    # "Versions can never be changed" is enforced by the database itself, not just by convention.
    op.execute("""
        CREATE FUNCTION forbid_version_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'dataset_versions rows are immutable; save a new version instead';
        END $$
    """)
    op.execute("""
        CREATE TRIGGER dataset_versions_immutable BEFORE UPDATE OR DELETE ON dataset_versions
        FOR EACH ROW EXECUTE FUNCTION forbid_version_change()
    """)
    op.execute("""
        CREATE TRIGGER dataset_versions_no_truncate BEFORE TRUNCATE ON dataset_versions
        FOR EACH STATEMENT EXECUTE FUNCTION forbid_version_change()
    """)

    for table in ("suggestions", "dataset_versions"):
        for statement in tenant_rls_statements(table):
            op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE dataset_versions")
    op.execute("DROP TABLE suggestions")
    op.execute("DROP FUNCTION forbid_version_change()")

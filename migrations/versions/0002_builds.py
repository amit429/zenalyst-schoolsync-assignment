"""Builds: jobs (also the queue), the per-version pointer to the live clean table, rejected values.

Revision ID: 0002_builds
Revises: 0001_registry

Clean tables themselves are created at build time as clean.b_<build_no> (one per build attempt);
the `clean` schema holds nothing else.
"""
from alembic import op

from migrations.rls import tenant_rls_statements

revision = "0002_builds"
down_revision = "0001_registry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA clean")
    op.execute("CREATE SEQUENCE build_no_seq")

    # One row = one job = one build attempt = one clean table (clean.b_<build_no>).
    op.execute("""
        CREATE TABLE build_jobs (
            job_id         UUID PRIMARY KEY,                    -- public, unguessable
            build_no       BIGINT NOT NULL UNIQUE DEFAULT nextval('build_no_seq'),  -- internal; names the table
            tenant_id      TEXT NOT NULL,
            dataset        TEXT NOT NULL,
            version        INTEGER NOT NULL,
            status         TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
            rows_received  INTEGER,
            rows_loaded    INTEGER,
            rows_rejected  INTEGER,
            error          TEXT,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            started_at     TIMESTAMPTZ,
            finished_at    TIMESTAMPTZ,
            superseded_at  TIMESTAMPTZ,    -- when a newer build of the same version replaced this one
            cleaned_at     TIMESTAMPTZ,    -- when its clean table and rejected values were dropped
            FOREIGN KEY (tenant_id, dataset, version) REFERENCES dataset_versions (tenant_id, dataset, version)
        )
    """)
    op.execute("CREATE INDEX build_jobs_queue_idx ON build_jobs (created_at) WHERE status = 'queued'")
    op.execute("CREATE INDEX build_jobs_cleanup_idx ON build_jobs (superseded_at) "
               "WHERE superseded_at IS NOT NULL AND cleaned_at IS NULL")

    # Which build readers of each version use. Mutable, unlike dataset_versions.
    op.execute("""
        CREATE TABLE version_builds (
            tenant_id   TEXT NOT NULL,
            dataset     TEXT NOT NULL,
            version     INTEGER NOT NULL,
            build_no    BIGINT NOT NULL REFERENCES build_jobs (build_no),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, dataset, version),
            FOREIGN KEY (tenant_id, dataset, version) REFERENCES dataset_versions (tenant_id, dataset, version)
        )
    """)

    # Every value that could not be loaded, tied to the build that produced it.
    op.execute("""
        CREATE TABLE rejected_values (
            tenant_id    TEXT NOT NULL,
            build_no     BIGINT NOT NULL,
            source_file  TEXT NOT NULL,
            source_row   INTEGER NOT NULL,
            raw_id       BIGINT NOT NULL,              -- tiebreak when a file repeats a row number
            column_name  TEXT,                         -- source column name; NULL for duplicate_id
            value        TEXT,                         -- as received; NULL if the key was missing
            reason       TEXT NOT NULL CHECK (reason IN ('cannot_convert', 'empty_not_allowed', 'duplicate_id'))
        )
    """)
    op.execute("CREATE INDEX rejected_values_page_idx ON rejected_values "
               "(build_no, source_file, source_row, raw_id, column_name)")

    for table in ("build_jobs", "version_builds", "rejected_values"):
        for statement in tenant_rls_statements(table):
            op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE rejected_values")
    op.execute("DROP TABLE version_builds")
    op.execute("DROP TABLE build_jobs")
    op.execute("DROP SEQUENCE build_no_seq")
    op.execute("DROP SCHEMA clean CASCADE")   # every clean.b_<n> table goes with it

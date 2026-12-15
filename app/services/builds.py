"""Enqueue, run, recover and clean up builds (architecture decisions D4, D5, D6)."""
from __future__ import annotations

import logging
import time
import uuid
from typing import Any

import psycopg
from psycopg_pool import ConnectionPool

from app.db import activation_repo, build_sql, jobs_repo, raw_rows, versions_repo
from app.db.build_sql import BuildCounts, BuildError
from app.db.jobs_repo import Job
from app.db.locks import lock_dataset
from app.db.tenancy import set_tenant, set_worker_mode, tenant_transaction, worker_transaction
from app.errors import NotFound
from app.tenants import Tenant

logger = logging.getLogger(__name__)


def enqueue_build(pool: ConnectionPool, tenant: Tenant, dataset: str, version: int) -> Job:
    """Record a queued job. Its own transaction, so the job is committed (visible to workers) on return."""
    with tenant_transaction(pool, tenant.id) as conn:
        if not raw_rows.dataset_exists(conn, tenant, dataset):
            raise NotFound(f"Dataset {dataset!r} has no raw rows for this tenant.")
        if versions_repo.get(conn, tenant, dataset, version) is None:
            raise NotFound(f"Dataset {dataset!r} has no version {version}.")
        return jobs_repo.enqueue(conn, tenant, dataset, version)


def get_job(conn: psycopg.Connection, tenant: Tenant, job_id: str) -> dict[str, Any]:
    """GET /jobs/{id}. A malformed id is simply not found (no hint about id formats)."""
    try:
        parsed = uuid.UUID(job_id)
    except ValueError:
        raise NotFound(f"No job {job_id!r}.") from None
    job = jobs_repo.get(conn, tenant, parsed)
    if job is None:
        raise NotFound(f"No job {job_id!r}.")
    return job.to_dict()


def run_build(pool: ConnectionPool, job: Job) -> BuildCounts | None:
    """Build the clean table for `job`. Returns the counts, or None if the build failed (job marked failed)."""
    started = time.perf_counter()
    log = {"job_id": str(job.job_id), "tenant": job.tenant_id, "dataset": job.dataset, "version": job.version}
    try:
        with pool.connection() as conn:
            build_sql.lock_version_build(conn, job)          # before the snapshot: see build_sql
            try:
                with conn.transaction():
                    # The whole build sees one frozen snapshot of raw_records (D6, race 2).
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    set_tenant(conn, job.tenant_id)
                    tenant = Tenant(job.tenant_id)
                    version = versions_repo.get(conn, tenant, job.dataset, job.version)
                    counts = build_sql.build_clean_table(conn, job, version.design)
            finally:
                build_sql.unlock_version_build(conn, job)
    except Exception as exc:  # noqa: BLE001 - any failure fails the job; details go to the log only
        logger.exception("build failed", extra=log)
        reason = str(exc) if isinstance(exc, BuildError) else "The build failed unexpectedly."
        _fail(pool, job, f"{reason} Quote job {job.job_id} when reporting it.")
        return None
    _sync_stable_view(pool, job)
    logger.info("build succeeded", extra=log | {"rows_received": counts.received, "rows_loaded": counts.loaded,
                                                "rows_rejected": counts.rejected,
                                                "duration_ms": round((time.perf_counter() - started) * 1000)})
    return counts


def _sync_stable_view(pool: ConnectionPool, job: Job) -> None:
    """If the rebuilt version is the active one, move the stable view to the new build (bonus).

    A separate, short transaction under the activation lock, so it always acts on the committed active
    version. Until it commits, the view reads the previous build, which is complete and kept for the grace
    period. A failure here never fails the build: the next activation or rebuild syncs it again."""
    tenant = Tenant(job.tenant_id)
    try:
        with tenant_transaction(pool, tenant.id) as conn:
            lock_dataset(conn, tenant, job.dataset, "activation")
            active = activation_repo.get_active(conn, tenant, job.dataset, for_update=True)
            if active is None or active.version != job.version:
                return
            build_no = current_build_no(conn, tenant, job.dataset, job.version)
            design = versions_repo.get(conn, tenant, job.dataset, job.version).design
            activation_repo.replace_view(conn, tenant, job.dataset, build_no, design)
    except psycopg.Error:
        logger.exception("could not move the stable view to the new build", extra={"job_id": str(job.job_id)})


def current_build_no(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int) -> int | None:
    row = conn.execute("SELECT build_no FROM version_builds WHERE tenant_id = %s AND dataset = %s AND version = %s",
                       (tenant.id, dataset, version)).fetchone()
    return row[0] if row else None


def recover_interrupted(pool: ConnectionPool) -> int:
    """At startup: fail 'running' jobs nobody is building any more.

    A live builder (in any process) holds the job's version lock; if we can take it, nobody is building,
    so the job was interrupted. Its table never committed, so there is nothing to clean up."""
    recovered = 0
    with worker_transaction(pool) as conn:
        candidates = jobs_repo.running(conn)
    for job in candidates:
        with pool.connection() as conn:
            if not build_sql.try_lock_version_build(conn, job):
                continue
            try:
                with conn.transaction():
                    set_worker_mode(conn)
                    still = conn.execute("SELECT status FROM build_jobs WHERE job_id = %s FOR UPDATE",
                                         (job.job_id,)).fetchone()
                    if still and still[0] == "running":
                        jobs_repo.mark_failed(conn, job.job_id, "The build was interrupted by a service restart; "
                                                                "start it again.")
                        recovered += 1
            finally:
                build_sql.unlock_version_build(conn, job)
    if recovered:
        logger.warning("marked interrupted builds failed", extra={"count": recovered})
    return recovered


def cleanup(pool: ConnectionPool, grace_seconds: int) -> int:
    """Drop clean tables (and rejected values) of builds superseded more than `grace_seconds` ago.

    The grace period exists because a reader may have looked up the old build just before it was replaced
    and still be about to read it (D6, race 4)."""
    with worker_transaction(pool) as conn:
        candidates = jobs_repo.cleanable(conn, grace_seconds)
    cleaned = 0
    for job in candidates:
        try:
            with worker_transaction(pool) as conn:
                conn.execute("SET LOCAL lock_timeout = '2s'")   # never wait long behind a reader
                build_sql.drop_build(conn, Tenant(job.tenant_id), job.build_no)
                jobs_repo.mark_cleaned(conn, job.build_no)
            cleaned += 1
        except psycopg.Error:  # still in use (a view, a long reader): try again next round
            logger.info("cleanup deferred", extra={"build_no": job.build_no})
    return cleaned


def _fail(pool: ConnectionPool, job: Job, message: str) -> None:
    try:
        with worker_transaction(pool) as conn:
            jobs_repo.mark_failed(conn, job.job_id, message)
    except psycopg.Error:
        logger.exception("could not record build failure", extra={"job_id": str(job.job_id)})

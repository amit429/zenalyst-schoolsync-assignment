"""Build jobs, which are also the queue (architecture decision D5).

A job row is created 'queued'; a worker claims it with FOR UPDATE SKIP LOCKED (two workers, even in two
processes, never get the same job and never block each other); the build marks it 'succeeded' inside the
build's own transaction; failures mark it 'failed' with a safe message.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

from app.tenants import Tenant

_FIELDS = ("job_id, build_no, tenant_id, dataset, version, status, rows_received, rows_loaded, rows_rejected, "
           "error, superseded_at, cleaned_at")


@dataclass(frozen=True)
class Job:
    job_id: uuid.UUID
    build_no: int
    tenant_id: str
    dataset: str
    version: int
    status: str
    rows_received: int | None
    rows_loaded: int | None
    rows_rejected: int | None
    error: str | None
    superseded_at: datetime | None
    cleaned_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        """The openapi Job."""
        return {"job_id": str(self.job_id), "dataset": self.dataset, "version": self.version, "status": self.status,
                "rows_received": self.rows_received, "rows_loaded": self.rows_loaded,
                "rows_rejected": self.rows_rejected, "error": self.error}


def enqueue(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int, *, claimed: bool = False) -> Job:
    """A new job, 'queued' for the workers, or already 'running' when the caller builds it itself
    (activation), so no worker can claim the same job."""
    return _one(conn, "INSERT INTO build_jobs (job_id, tenant_id, dataset, version, status, started_at) "
                      "VALUES (%s, %s, %s, %s, %s, CASE WHEN %s THEN now() END) RETURNING " + _FIELDS,
                (uuid.uuid4(), tenant.id, dataset, version, "running" if claimed else "queued", claimed))


def get(conn: psycopg.Connection, tenant: Tenant, job_id: uuid.UUID) -> Job | None:
    return _one(conn, "SELECT " + _FIELDS + " FROM build_jobs WHERE tenant_id = %s AND job_id = %s",
                (tenant.id, job_id))


def claim_next(conn: psycopg.Connection) -> Job | None:
    """Worker mode. Oldest queued job -> 'running'; SKIP LOCKED lets concurrent claimers pass each other."""
    return _one(conn, "UPDATE build_jobs SET status = 'running', started_at = now() WHERE job_id = ("
                      "  SELECT job_id FROM build_jobs WHERE status = 'queued' ORDER BY created_at, build_no"
                      "  LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING " + _FIELDS, ())


# clock_timestamp(), not now(): now() is the start of the current transaction, and a build marks itself
# succeeded at the end of one long transaction.
def mark_succeeded(conn: psycopg.Connection, job_id: uuid.UUID, received: int, loaded: int, rejected: int) -> None:
    conn.execute("UPDATE build_jobs SET status = 'succeeded', rows_received = %s, rows_loaded = %s, "
                 "rows_rejected = %s, error = NULL, finished_at = clock_timestamp() WHERE job_id = %s",
                 (received, loaded, rejected, job_id))


def mark_failed(conn: psycopg.Connection, job_id: uuid.UUID, error: str) -> None:
    conn.execute("UPDATE build_jobs SET status = 'failed', error = %s, finished_at = clock_timestamp() WHERE job_id = %s",
                 (error, job_id))


def mark_superseded(conn: psycopg.Connection, build_no: int) -> None:
    conn.execute("UPDATE build_jobs SET superseded_at = now() WHERE build_no = %s", (build_no,))


def running(conn: psycopg.Connection) -> list[Job]:
    """Worker mode: jobs marked running (live elsewhere, or interrupted by a crash)."""
    with conn.cursor(row_factory=dict_row) as cur:
        return [Job(**row) for row in cur.execute("SELECT " + _FIELDS + " FROM build_jobs WHERE status = 'running'")]


def cleanable(conn: psycopg.Connection, grace_seconds: int) -> list[Job]:
    """Worker mode: builds replaced more than `grace_seconds` ago whose tables still exist."""
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute("SELECT " + _FIELDS + " FROM build_jobs WHERE superseded_at IS NOT NULL "
                           "AND cleaned_at IS NULL AND superseded_at < now() - make_interval(secs => %s) "
                           "ORDER BY build_no", (grace_seconds,))
        return [Job(**row) for row in rows]


def mark_cleaned(conn: psycopg.Connection, build_no: int) -> None:
    conn.execute("UPDATE build_jobs SET cleaned_at = now() WHERE build_no = %s", (build_no,))


def _one(conn: psycopg.Connection, query: str, params: tuple) -> Job | None:
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(query, params).fetchone()
    return Job(**row) if row else None

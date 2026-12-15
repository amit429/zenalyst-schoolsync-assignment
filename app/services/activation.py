"""Bonus: switch which version readers see, without downtime (architecture decision D8).

activate(n):  build n over the full history if it has no build (readers stay on the old version), then in
              ONE transaction under the per-dataset activation lock: verify (no lost rows, equal totals)
              and switch both the pointer (API readers) and the stable view (dashboards on PostgreSQL).
rollback(n):  if n is active, switch back to the version active before it, the same way.

Readers never see a mix: the API resolves one build per request (cursors pin it), and the view is
dropped and recreated inside the switching transaction, so it changes atomically at commit.
"""
from __future__ import annotations

from typing import Any

import psycopg
from psycopg_pool import ConnectionPool

from app.db import activation_repo, jobs_repo, raw_rows, versions_repo
from app.db.locks import lock_dataset
from app.db.tenancy import tenant_transaction
from app.errors import Conflict, NotBuilt, NotFound
from app.rules.activation import verdict
from app.rules.model import Design
from app.services import builds
from app.tenants import Tenant

SWITCH_LOCK_TIMEOUT = "10s"  # never wait forever behind a very long reader of the view


def activate(pool: ConnectionPool, tenant: Tenant, dataset: str, version: int) -> dict[str, Any]:
    with tenant_transaction(pool, tenant.id) as conn:
        _require_version(conn, tenant, dataset, version)
        active = activation_repo.get_active(conn, tenant, dataset)
        if active and active.version == version:
            return _result(dataset, version)                     # already active: no-op
        needs_build = builds.current_build_no(conn, tenant, dataset, version) is None

    if needs_build:
        # Built outside any lock and outside the switching transaction: readers keep the old version meanwhile.
        with tenant_transaction(pool, tenant.id) as conn:
            job = jobs_repo.enqueue(conn, tenant, dataset, version, claimed=True)
        if builds.run_build(pool, job) is None:
            with tenant_transaction(pool, tenant.id) as conn:
                failed = jobs_repo.get(conn, tenant, job.job_id)
            raise Conflict(f"Version {version} could not be built, so it was not activated. {failed.error}",
                           code="activation_failed")

    with tenant_transaction(pool, tenant.id) as conn:
        lock_dataset(conn, tenant, dataset, "activation")
        conn.execute("SELECT set_config('lock_timeout', %s, true)", (SWITCH_LOCK_TIMEOUT,))
        active = activation_repo.get_active(conn, tenant, dataset, for_update=True)
        if active and active.version == version:
            return _result(dataset, version)                     # someone else activated it meanwhile
        new_build = builds.current_build_no(conn, tenant, dataset, version)
        new_design = versions_repo.get(conn, tenant, dataset, version).design
        if active:
            _verify(conn, tenant, dataset, active.version, new_build, new_design)
        history = active.history + [active.version] if active else []
        activation_repo.set_active(conn, tenant, dataset, version, history)
        activation_repo.replace_view(conn, tenant, dataset, new_build, new_design)
    return _result(dataset, version)


def rollback(pool: ConnectionPool, tenant: Tenant, dataset: str, version: int) -> dict[str, Any]:
    with tenant_transaction(pool, tenant.id) as conn:
        _require_version(conn, tenant, dataset, version)
        lock_dataset(conn, tenant, dataset, "activation")
        conn.execute("SELECT set_config('lock_timeout', %s, true)", (SWITCH_LOCK_TIMEOUT,))
        active = activation_repo.get_active(conn, tenant, dataset, for_update=True)
        if active is None or active.version != version:
            current = active.version if active else "none"
            raise Conflict(f"Version {version} is not the active version (active: {current}); only the active "
                           "version can be rolled back.", code="not_active")
        if not active.history:
            raise Conflict(f"Version {version} was the first version activated; there is nothing to roll back to.",
                           code="nothing_to_roll_back")
        previous = active.history[-1]
        build_no = builds.current_build_no(conn, tenant, dataset, previous)
        if build_no is None:
            raise NotBuilt(f"Version {previous} has no completed build to switch back to.")
        activation_repo.set_active(conn, tenant, dataset, previous, active.history[:-1])
        activation_repo.replace_view(conn, tenant, dataset, build_no,
                                     versions_repo.get(conn, tenant, dataset, previous).design)
    return _result(dataset, previous)


def _verify(conn: psycopg.Connection, tenant: Tenant, dataset: str, active_version: int, new_build: int,
            new_design: Design) -> None:
    active_build = builds.current_build_no(conn, tenant, dataset, active_version)
    active_design = versions_repo.get(conn, tenant, dataset, active_version).design
    lost = activation_repo.lost_rows(conn, active_build, new_build)
    totals = activation_repo.compare_totals(conn, active_build, active_design, new_build, new_design)
    result = verdict(lost, totals)
    if not result.ok:
        raise Conflict("Activation refused: " + " ".join(result.problems) + " Readers stay on version "
                       f"{active_version}.", code="activation_refused")


def _require_version(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int) -> None:
    if not raw_rows.dataset_exists(conn, tenant, dataset):
        raise NotFound(f"Dataset {dataset!r} has no raw rows for this tenant.")
    if versions_repo.get(conn, tenant, dataset, version) is None:
        raise NotFound(f"Dataset {dataset!r} has no version {version}.")


def _result(dataset: str, version: int) -> dict[str, Any]:
    return {"dataset": dataset, "active_version": version}

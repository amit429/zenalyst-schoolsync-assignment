"""Saved versions of a dataset's design (read side; saving happens in services.suggestions)."""
from __future__ import annotations

from typing import Any

import psycopg

from app.db import raw_rows, versions_repo
from app.errors import NotFound
from app.tenants import Tenant


def list_versions(conn: psycopg.Connection, tenant: Tenant, dataset: str) -> dict[str, Any]:
    _require_dataset(conn, tenant, dataset)
    return {"dataset": dataset, "versions": [v.summary() for v in versions_repo.list_versions(conn, tenant, dataset)]}


def get_version(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int) -> dict[str, Any]:
    _require_dataset(conn, tenant, dataset)
    saved = versions_repo.get(conn, tenant, dataset, version)
    if saved is None:
        raise NotFound(f"Dataset {dataset!r} has no version {version}.")
    return saved.detail(dataset)


def _require_dataset(conn: psycopg.Connection, tenant: Tenant, dataset: str) -> None:
    if not raw_rows.dataset_exists(conn, tenant, dataset):
        raise NotFound(f"Dataset {dataset!r} has no raw rows for this tenant.")

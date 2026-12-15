"""Which version and build a read uses, and paging through it.

Version resolution (openapi GET /rows):
  cursor given      -> the cursor's version (if ?version is also given it must match, else 422)
  ?version given    -> that version (404 if it doesn't exist)
  neither (rows)    -> the active version (bonus), else the highest version with a completed build
Build resolution:
  the cursor's build if it still exists, so a listing stays on the build it started on (no mixing);
  otherwise the version's current build; none -> 409 not_built.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg

from app.db import activation_repo, clean_read, raw_rows, versions_repo
from app.errors import NotBuilt, NotFound, Unprocessable
from app.rules.cursors import Cursor, CursorError, decode_cursor, encode_cursor
from app.rules.model import Design
from app.services.builds import current_build_no
from app.tenants import Tenant


@dataclass(frozen=True)
class ReadTarget:
    version: int
    build_no: int
    design: Design


def rows_page(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int | None, limit: int,
              cursor_text: str | None) -> str:
    """GET /rows as a ready JSON body (row objects are produced by PostgreSQL and spliced in verbatim)."""
    cursor = _decode(cursor_text)
    target = resolve(conn, tenant, dataset, version, cursor, allow_default=True)
    rows, build_no = _with_fallback(conn, tenant, dataset, target,
                                    lambda b: clean_read.rows_page(conn, b, target.design, cursor, limit + 1))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        _, source_file, source_row, raw_id = rows[-1]
        next_cursor = encode_cursor(Cursor(target.version, build_no, source_file, source_row, raw_id))
    return ('{"dataset":' + json.dumps(dataset) + ',"version":' + str(target.version) + ',"rows":['
            + ",".join(row[0] for row in rows) + '],"next_cursor":' + json.dumps(next_cursor) + "}")


def rejected_page(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int, limit: int,
                  cursor_text: str | None) -> dict[str, Any]:
    cursor = _decode(cursor_text)
    target = resolve(conn, tenant, dataset, version, cursor, allow_default=False)
    rows, build_no = _with_fallback(conn, tenant, dataset, target,
                                    lambda b: clean_read.rejected_page(conn, tenant, b, cursor, limit + 1))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        source_file, source_row, raw_id, column, _, _ = rows[-1]
        next_cursor = encode_cursor(Cursor(target.version, build_no, source_file, source_row, raw_id,
                                           column=column or ""))
    items = [{"source_file": f, "source_row": r, "column": c, "value": v, "reason": reason}
             for f, r, _, c, v, reason in rows]
    return {"dataset": dataset, "version": target.version, "items": items, "next_cursor": next_cursor}


def resolve(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int | None, cursor: Cursor | None,
            *, allow_default: bool) -> ReadTarget:
    if not raw_rows.dataset_exists(conn, tenant, dataset):
        raise NotFound(f"Dataset {dataset!r} has no raw rows for this tenant.")
    if cursor is not None:
        if version is not None and version != cursor.version:
            raise Unprocessable("The cursor belongs to a different version than the one requested.",
                                code="invalid_cursor")
        version = cursor.version
    if version is None and allow_default:
        version = default_version(conn, tenant, dataset)
        if version is None:
            raise NotBuilt(f"Dataset {dataset!r} has no completed build yet; build a version first.")
    saved = versions_repo.get(conn, tenant, dataset, version)
    if saved is None:
        raise NotFound(f"Dataset {dataset!r} has no version {version}.")
    current = current_build_no(conn, tenant, dataset, version)
    if current is None:
        raise NotBuilt(f"Version {version} of {dataset!r} has no completed build; "
                       f"POST /datasets/{dataset}/builds to build it.")
    build_no = current
    if cursor is not None and cursor.build_no != current:
        build_no = _cursor_build(conn, tenant, dataset, version, cursor.build_no) or current
    return ReadTarget(version, build_no, saved.design)


def default_version(conn: psycopg.Connection, tenant: Tenant, dataset: str) -> int | None:
    """The version GET /rows reads when none is given: the active version if one has been activated (bonus),
    otherwise the highest version with a completed build."""
    active = activation_repo.get_active(conn, tenant, dataset)
    if active is not None:
        return active.version
    row = conn.execute("SELECT max(version) FROM version_builds WHERE tenant_id = %s AND dataset = %s",
                       (tenant.id, dataset)).fetchone()
    return row[0]


def _cursor_build(conn: psycopg.Connection, tenant: Tenant, dataset: str, version: int, build_no: int) -> int | None:
    """The cursor's build if it is a real, still-present build of this version; None if it was cleaned up.
    A build number that isn't this version's at all means a forged cursor: 422."""
    row = conn.execute("SELECT cleaned_at FROM build_jobs WHERE tenant_id = %s AND dataset = %s AND version = %s "
                       "AND build_no = %s AND status = 'succeeded'", (tenant.id, dataset, version, build_no)).fetchone()
    if row is None:
        raise Unprocessable("The cursor is not valid for this dataset and version.", code="invalid_cursor")
    return build_no if row[0] is None else None


def _with_fallback(conn: psycopg.Connection, tenant: Tenant, dataset: str, target: ReadTarget,
                   read: Callable[[int], list]) -> tuple[list, int]:
    """Read the target build -> (rows, build actually read). If its table vanished in the meantime (cleaned up
    after the grace period), read the version's current build instead. The savepoint keeps the request's
    transaction usable after the failed attempt (D6, race 4)."""
    try:
        with conn.transaction():
            return read(target.build_no), target.build_no
    except psycopg.errors.UndefinedTable:
        current = current_build_no(conn, tenant, dataset, target.version)
        if current is None or current == target.build_no:
            raise
        return read(current), current


def _decode(cursor_text: str | None) -> Cursor | None:
    if cursor_text is None:
        return None
    try:
        return decode_cursor(cursor_text)
    except CursorError:
        raise Unprocessable("The cursor is not valid; start again without one.", code="invalid_cursor") from None

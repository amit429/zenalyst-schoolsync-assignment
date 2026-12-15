"""POST /joins/check: resolve each side like GET /rows does, then measure and classify."""
from __future__ import annotations

from typing import Any

import psycopg

from app.db.join_sql import join_stats
from app.errors import Unprocessable
from app.rules.joins import classify
from app.rules.model import Column
from app.services.reads import ReadTarget, resolve
from app.tenants import Tenant


def check_join(conn: psycopg.Connection, tenant: Tenant, left: dict, right: dict) -> dict[str, Any]:
    left_target, left_column = _side(conn, tenant, left)
    right_target, right_column = _side(conn, tenant, right)
    if left_column.type is not right_column.type:
        raise Unprocessable(f"Can't compare {left_column.meaning.value} ({left_column.type.value}) with "
                            f"{right_column.meaning.value} ({right_column.type.value}): the types differ.",
                            code="invalid_join")
    stats = join_stats(conn, left_target.build_no, left_column.meaning.value,
                       right_target.build_no, right_column.meaning.value)
    return classify(stats)


def _side(conn: psycopg.Connection, tenant: Tenant, side: dict) -> tuple[ReadTarget, Column]:
    # Same version default as GET /rows; 404 unknown dataset/version, 409 no completed build.
    target = resolve(conn, tenant, side["dataset"], side.get("version"), None, allow_default=True)
    column = next((c for c in target.design if c.meaning.value == side["column"]), None)
    if column is None:
        raise Unprocessable(f"Version {target.version} of {side['dataset']!r} has no {side['column']!r} column.",
                            code="invalid_join")
    return target, column

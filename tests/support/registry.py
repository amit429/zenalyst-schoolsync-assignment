"""Save a version directly (bypassing checks), to build designs that deliberately have bad values."""
from __future__ import annotations

import uuid

from app.db import suggestions_repo, versions_repo
from app.db.tenancy import tenant_transaction
from app.rules.model import Column
from app.rules.versions import design_hash
from app.tenants import Tenant


def save_version(pool, tenant: Tenant, dataset: str, columns: list[dict]) -> int:
    design = tuple(Column.from_dict(c) for c in columns)
    with tenant_transaction(pool, tenant.id) as conn:
        latest = versions_repo.latest(conn, tenant, dataset)
        number = latest.version + 1 if latest else 1
        sid = uuid.uuid4()
        suggestions_repo.insert(conn, tenant, sid, dataset, design, "approved", {})
        versions_repo.insert(conn, tenant, dataset, number, design, design_hash(design),
                             "first_version" if number == 1 else "other", sid)
    return number


def col(source, meaning, typ="text", empty=True, pid=False, **extra) -> dict:
    return {"source_name": source, "meaning": meaning, "type": typ, "can_be_empty": empty, "part_of_id": pid,
            "empty_values": [], **extra}

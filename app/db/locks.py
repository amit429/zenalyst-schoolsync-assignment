"""Per-dataset advisory locks (architecture decision D6).

pg_advisory_xact_lock holds until the transaction ends, so a lock can never be leaked. Different
purposes use different keys, so a long activation build doesn't block suggestions for the same dataset.
A hash collision between two datasets only makes them wait for each other; it never affects results.
"""
from typing import Literal

import psycopg

from app.tenants import Tenant

LockPurpose = Literal["registry", "activation"]


def lock_dataset(conn: psycopg.Connection, tenant: Tenant, dataset: str, purpose: LockPurpose) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{purpose}/{tenant.id}/{dataset}",))

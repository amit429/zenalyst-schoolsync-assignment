"""API keys and the school groups (tenants) they belong to.

The key → tenant map is configuration (seed/tenants.json by default). Tenant IDs are validated at
startup because they later become PostgreSQL schema names for the stable read views.
"""
from __future__ import annotations

import hmac
import json
import re
from dataclasses import dataclass
from pathlib import Path

TENANT_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class TenantConfigError(Exception):
    """The tenants file is missing or malformed."""


@dataclass(frozen=True)
class Tenant:
    id: str


class TenantRegistry:
    def __init__(self, keys: dict[str, Tenant]):
        self._keys = keys

    @classmethod
    def load(cls, path: Path) -> TenantRegistry:
        try:
            raw = json.loads(Path(path).read_text())
        except FileNotFoundError:
            raise TenantConfigError(f"Tenants file {path} does not exist") from None
        except (OSError, ValueError) as exc:
            raise TenantConfigError(f"Tenants file {path} is not readable JSON: {exc}") from None
        if not isinstance(raw, dict):
            raise TenantConfigError(f"Tenants file {path} must be a JSON object of api_key -> tenant_id")

        keys: dict[str, Tenant] = {}
        for key, tenant_id in raw.items():
            if not key or not isinstance(tenant_id, str):
                raise TenantConfigError(f"Tenants file {path}: every entry needs a non-empty key and a string tenant id")
            if not TENANT_ID_RE.match(tenant_id):
                raise TenantConfigError(
                    f"Tenants file {path}: tenant id {tenant_id!r} must match {TENANT_ID_RE.pattern}"
                )
            keys[key] = Tenant(tenant_id)
        return cls(keys)

    def tenant_for_key(self, key: str | None) -> Tenant | None:
        if not key:
            return None
        # Compare against every key in constant time, so response timing doesn't hint at partial matches.
        found = None
        for candidate, tenant in self._keys.items():
            if hmac.compare_digest(candidate.encode(), key.encode()):
                found = tenant
        return found

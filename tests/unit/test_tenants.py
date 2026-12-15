import json
from pathlib import Path

import pytest

from app.tenants import Tenant, TenantConfigError, TenantRegistry


def write_keys(tmp_path: Path, content) -> Path:
    path = tmp_path / "tenants.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    return path


def test_known_key_maps_to_tenant(tmp_path):
    registry = TenantRegistry.load(write_keys(tmp_path, {"k1": "green_valley"}))
    assert registry.tenant_for_key("k1") == Tenant("green_valley")


@pytest.mark.parametrize("key", ["nope", "", None, "k1 ", "K1"])
def test_unknown_empty_and_missing_keys_map_to_none(tmp_path, key):
    registry = TenantRegistry.load(write_keys(tmp_path, {"k1": "green_valley"}))
    assert registry.tenant_for_key(key) is None


def test_loads_the_real_seed_file():
    registry = TenantRegistry.load(Path("seed/tenants.json"))
    assert registry.tenant_for_key("gv_live_7f3a9c51e2") == Tenant("green_valley")
    assert registry.tenant_for_key("sr_live_2b81d4a6f0") == Tenant("sunrise")


@pytest.mark.parametrize("tenant_id", ["Green Valley", "x;drop", "", "1abc", "a" * 41])
def test_invalid_tenant_id_rejected(tmp_path, tenant_id):
    with pytest.raises(TenantConfigError):
        TenantRegistry.load(write_keys(tmp_path, {"k": tenant_id}))


@pytest.mark.parametrize("content", ["[1, 2]", "not json", '{"k": 5}', '{"": "green_valley"}'])
def test_malformed_file_rejected_and_names_the_file(tmp_path, content):
    path = write_keys(tmp_path, content)
    with pytest.raises(TenantConfigError, match="tenants.json"):
        TenantRegistry.load(path)


def test_missing_file_rejected(tmp_path):
    with pytest.raises(TenantConfigError, match="missing.json"):
        TenantRegistry.load(tmp_path / "missing.json")

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings

SETTINGS_ENV = (
    "DATABASE_URL", "TENANTS_FILE", "WORKER_THREADS", "BUILD_CLEANUP_GRACE_SECONDS",
    "DB_POOL_MAX_SIZE", "LOG_LEVEL",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in SETTINGS_ENV:
        monkeypatch.delenv(name, raising=False)


def make_settings() -> Settings:
    # _env_file=None: these tests must not depend on a developer's local .env file.
    return Settings(_env_file=None)


def test_reads_values_from_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x/y")
    monkeypatch.setenv("WORKER_THREADS", "3")
    settings = make_settings()
    assert settings.database_url == "postgresql://x/y"
    assert settings.worker_threads == 3


def test_defaults_apply(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x/y")
    settings = make_settings()
    assert settings.tenants_file == Path("seed/tenants.json")
    assert settings.worker_threads == 2
    assert settings.build_cleanup_grace_seconds == 300
    assert settings.db_pool_max_size == 20
    assert settings.log_level == "INFO"


def test_missing_database_url_is_an_error():
    with pytest.raises(ValidationError):
        make_settings()


def test_zero_workers_rejected(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x/y")
    monkeypatch.setenv("WORKER_THREADS", "0")
    with pytest.raises(ValidationError):
        make_settings()

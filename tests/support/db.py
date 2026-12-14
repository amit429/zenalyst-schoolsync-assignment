"""Helpers for tests that need a real PostgreSQL (TEST_DATABASE_URL)."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[2]


def _load_seed_ddl() -> str:
    # Use the seed loader's own DDL so the test database's raw_records is identical to production's.
    spec = importlib.util.spec_from_file_location("load_seed", ROOT / "seed" / "load_seed.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.DDL


RAW_RECORDS_DDL = _load_seed_ddl()


def test_database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; database tests need a PostgreSQL test database")
    return url


def alembic_config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.attributes["database_url"] = url
    return config


def prepare_test_database(url: str) -> None:
    """Migrate the test database to head and make sure raw_records exists."""
    command.upgrade(alembic_config(url), "head")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(RAW_RECORDS_DDL)

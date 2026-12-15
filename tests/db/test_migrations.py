import uuid
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql
from alembic import command
from alembic.script import ScriptDirectory

from tests.support.db import alembic_config


def _url_for_database(url: str, dbname: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path="/" + dbname))


def test_upgrade_head_on_empty_database(test_db_url):
    name = f"schoolsync_mig_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(test_db_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        url = _url_for_database(test_db_url, name)
        command.upgrade(alembic_config(url), "head")
        command.upgrade(alembic_config(url), "head")  # running it again is safe
        command.downgrade(alembic_config(url), "base")  # every migration can be undone...
        command.upgrade(alembic_config(url), "head")    # ...and re-applied
        config = alembic_config(url)
        head = ScriptDirectory.from_config(config).get_current_head()
        with psycopg.connect(url) as conn:
            current = conn.execute(
                "SELECT version_num FROM alembic_version" if _has_version_table(conn) else "SELECT NULL"
            ).fetchone()[0]
            assert current == head
            # Our migrations must never create or change the seed loader's table.
            assert conn.execute("SELECT to_regclass('raw_records')").fetchone()[0] is None
    finally:
        with psycopg.connect(test_db_url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def _has_version_table(conn) -> bool:
    return conn.execute("SELECT to_regclass('alembic_version')").fetchone()[0] is not None

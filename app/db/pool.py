"""The connection pool shared by request handlers and build workers."""
from psycopg_pool import ConnectionPool

from app.config import Settings


def create_pool(settings: Settings) -> ConnectionPool:
    """Create (but don't open) the pool. Connections are in autocommit mode: every unit of work
    opens an explicit `conn.transaction()`, so transaction boundaries are always visible in code."""
    return ConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=settings.db_pool_max_size,
        kwargs={"autocommit": True},
        name="schoolsync",
        open=False,
    )

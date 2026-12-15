"""Application factory: `uvicorn --factory app.main:create_app`."""
from __future__ import annotations

import logging
from collections.abc import Sequence
from contextlib import asynccontextmanager

import psycopg
from fastapi import APIRouter, FastAPI
from psycopg_pool import PoolTimeout

from app.api import activation, builds, joins, reads, suggestions, versions
from app.api.deps import tenant_fallback_router
from app.config import Settings
from app.db.pool import create_pool
from app.db.tenancy import role_bypasses_rls
from app.errors import ServiceUnavailable, install_error_handlers
from app.logging import configure_logging
from app.middleware import RequestContextMiddleware
from app.tenants import TenantRegistry
from app.worker import BuildWorker

logger = logging.getLogger("app")


def create_app(settings: Settings | None = None, *, start_workers: bool = True,
               routers: Sequence[APIRouter] = ()) -> FastAPI:
    """Build the app. `routers` are extra routers (tests), mounted after ours and before the 404 fallback."""
    settings = settings or Settings()
    configure_logging(settings.log_level)
    tenants = TenantRegistry.load(settings.tenants_file)
    pool = create_pool(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool.open(wait=True, timeout=10)
        with pool.connection() as conn:
            if role_bypasses_rls(conn):
                logger.warning("database role bypasses row-level security; tenant isolation relies on "
                               "the explicit tenant filters in every query")
        if start_workers:
            app.state.worker = BuildWorker(pool, settings)
            app.state.worker.start()
        logger.info("service started")
        try:
            yield
        finally:
            if app.state.worker is not None:
                app.state.worker.stop()
            pool.close()
            logger.info("service stopped")

    app = FastAPI(title="SchoolSync schema registry and clean-table service", version="1.0.0",
                  lifespan=lifespan)
    app.state.settings = settings
    app.state.tenants = tenants
    app.state.pool = pool
    app.state.worker = None   # set in lifespan when start_workers
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict:
        try:
            with pool.connection(timeout=2) as conn:
                conn.execute("SELECT 1")
        except (psycopg.Error, PoolTimeout):
            raise ServiceUnavailable("The database is not reachable.", code="database_unavailable") from None
        return {"status": "ok"}

    for router in (suggestions.router, versions.router, builds.router, reads.router, joins.router, activation.router, *routers):
        app.include_router(router)
    app.include_router(tenant_fallback_router())  # must stay last
    return app

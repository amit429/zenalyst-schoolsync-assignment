import io
import json
import logging

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.api.deps import require_tenant, tenant_router, tenant_tx
from app.config import Settings
from app.logging import make_handler
from app.main import create_app
from app.tenants import Tenant
from tests.support.db import prepare_test_database, test_database_url

GV_KEY = "gv_live_7f3a9c51e2"
SR_KEY = "sr_live_2b81d4a6f0"


class EchoBody(BaseModel):
    name: str


@pytest.fixture(scope="session")
def test_db_url() -> str:
    url = test_database_url()
    prepare_test_database(url)
    return url


@pytest.fixture
def app(test_db_url):
    # Test-only routes mounted exactly like real ones, to exercise the shared tenant plumbing.
    probe = tenant_router()

    @probe.get("/_probe")
    def probe_tenant(tenant: Tenant = Depends(require_tenant), conn=Depends(tenant_tx)):
        db_tenant = conn.execute("SELECT current_setting('app.tenant_id', true)").fetchone()[0]
        return {"tenant": tenant.id, "db_tenant": db_tenant}

    @probe.get("/_log")
    def log_something():
        logging.getLogger("app.test").info("inside the endpoint")
        return {"ok": True}

    @probe.get("/_boom")
    def boom():
        raise RuntimeError("secret internals")

    @probe.post("/_echo")
    def echo(body: EchoBody):
        return body

    return create_app(Settings(database_url=test_db_url, _env_file=None), routers=[probe])


@pytest.fixture
def client(app):
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def logs():
    """Capture the app's JSON log lines."""
    stream = io.StringIO()
    handler = make_handler(stream)
    root = logging.getLogger()
    root.addHandler(handler)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    root.removeHandler(handler)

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


# -- helpers for endpoint tests --------------------------------------------------------------------------

PROBLEM = "application/problem+json"


class Api:
    """A client for one tenant: paths are relative to /v1/tenants/{tenant}."""

    def __init__(self, client: TestClient, tenant: str, key: str):
        self.client, self.tenant, self.key = client, tenant, key

    def get(self, path, **kw):
        return self.client.get(f"/v1/tenants/{self.tenant}{path}", headers={"X-Api-Key": self.key}, **kw)

    def post(self, path, json=None, **kw):
        return self.client.post(f"/v1/tenants/{self.tenant}{path}", json=json, headers={"X-Api-Key": self.key}, **kw)

    def suggest(self, dataset, columns, expect=201):
        r = self.post("/suggestions", {"tenant_id": self.tenant, "dataset": dataset, "columns": columns})
        assert r.status_code == expect, r.text
        return r.json()

    def approve(self, suggestion_id, columns=None, expect=200):
        body = {"approved_by": "tests"} | ({"columns": columns} if columns is not None else {})
        r = self.post(f"/suggestions/{suggestion_id}/approve", body)
        assert r.status_code == expect, r.text
        return r.json()


def col(source, meaning, typ="text", empty=False, pid=False, **extra) -> dict:
    return {"source_name": source, "meaning": meaning, "type": typ, "can_be_empty": empty, "part_of_id": pid,
            "confidence": 0.9, **extra}


def check(result, name, column=None):
    return next((c for c in result["checks"] if c["check"] == name and c["column"] == column), None)


def failing(result) -> set:
    return {(c["check"], c["column"]) for c in result["checks"] if not c["passed"]}


@pytest.fixture
def gv(client):
    return Api(client, "green_valley", GV_KEY)


@pytest.fixture
def sr(client):
    return Api(client, "sunrise", SR_KEY)


@pytest.fixture
def raw(test_db_url):
    """make(tenant, rows) -> new dataset name with those raw rows; add(tenant, name, rows) appends."""
    import psycopg

    from tests.support.raw import insert_raw, make_dataset

    conn = psycopg.connect(test_db_url, autocommit=True)

    class Raw:
        @staticmethod
        def make(tenant, rows, prefix="t"):
            return make_dataset(conn, tenant, rows, prefix)

        @staticmethod
        def add(tenant, name, rows):
            insert_raw(conn, tenant, name, rows)

    yield Raw
    conn.close()


def build(api: Api, dataset: str, version: int, timeout: float = 60) -> dict:
    """Start a build and poll the job until it finishes (like the public tests do)."""
    import time

    r = api.post(f"/datasets/{dataset}/builds", {"version": version})
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = api.get(f"/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"build of {dataset} v{version} did not finish")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.errors import Conflict, NotBuilt, NotFound, install_error_handlers

PROBLEM = "application/problem+json"


class Body(BaseModel):
    name: str
    size: int


@pytest.fixture
def client():
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/not-found")
    def not_found():
        raise NotFound("Dataset 'x' not found")

    @app.get("/conflict")
    def conflict():
        raise Conflict("Checks still fail", code="checks_failed", extra={"result": {"a": 1}})

    @app.get("/not-built")
    def not_built():
        raise NotBuilt("Version 2 has no completed build")

    @app.post("/body")
    def body(payload: Body):
        return payload

    @app.get("/boom")
    def boom():
        raise RuntimeError("secret internals")

    return TestClient(app, raise_server_exceptions=False)


def assert_problem(response, status: int, code: str) -> dict:
    assert response.status_code == status
    assert response.headers["content-type"].startswith(PROBLEM)
    body = response.json()
    assert {"type", "title", "status", "detail"} <= body.keys()
    assert body["status"] == status
    assert body["type"] == f"https://schoolsync.example/problems/{code}"
    return body


def test_problem_error_shape(client):
    body = assert_problem(client.get("/not-found"), 404, "not_found")
    assert body == {
        "type": "https://schoolsync.example/problems/not_found",
        "title": "Not found",
        "status": 404,
        "detail": "Dataset 'x' not found",
    }


def test_custom_code_and_extra_fields(client):
    body = assert_problem(client.get("/conflict"), 409, "checks_failed")
    assert body["result"] == {"a": 1}
    assert body["detail"] == "Checks still fail"


def test_not_built_type_ends_with_not_built(client):
    body = assert_problem(client.get("/not-built"), 409, "not_built")
    assert body["type"].endswith("not_built")


def test_validation_error_is_422_problem(client):
    body = assert_problem(client.post("/body", json={"name": "a", "size": "big"}), 422, "invalid_request")
    assert "body.size" in body["detail"]


def test_validation_error_does_not_echo_input_values(client):
    response = client.post("/body", json={"name": "a", "size": "SENSITIVE-VALUE"})
    assert "SENSITIVE-VALUE" not in response.text


def test_unknown_route_is_404_problem(client):
    assert_problem(client.get("/nowhere"), 404, "not_found")


def test_wrong_method_is_405_problem(client):
    assert_problem(client.post("/not-found"), 405, "method_not_allowed")


def test_unhandled_exception_is_500_without_trace(client):
    response = client.get("/boom")
    assert_problem(response, 500, "internal_error")
    assert "secret internals" not in response.text
    assert "Traceback" not in response.text

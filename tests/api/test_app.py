import re

from tests.api.conftest import GV_KEY

PROBLEM = "application/problem+json"


def test_healthz_ok_without_a_key(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_request_id_is_generated_and_echoed(client):
    generated = client.get("/healthz").headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", generated)
    assert client.get("/healthz", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == "abc-123"
    replaced = client.get("/healthz", headers={"X-Request-ID": "bad id!"}).headers["X-Request-ID"]
    assert replaced != "bad id!" and re.fullmatch(r"[0-9a-f]{32}", replaced)


def test_error_responses_carry_the_request_id(client):
    response = client.get("/v1/tenants/green_valley/_probe", headers={"X-Request-ID": "err-1"})
    assert response.status_code == 401
    assert response.headers["X-Request-ID"] == "err-1"


def test_log_lines_carry_request_id_and_tenant(client, logs):
    client.get("/v1/tenants/green_valley/_log", headers={"X-Api-Key": GV_KEY, "X-Request-ID": "t-1"})
    lines = [line for line in logs() if line["request_id"] == "t-1"]
    endpoint = next(line for line in lines if line["message"] == "inside the endpoint")
    access = next(line for line in lines if line["logger"] == "app.access")
    assert endpoint["tenant"] == "green_valley"
    assert access["tenant"] == "green_valley"
    assert access["status"] == 200
    assert access["method"] == "GET"
    assert access["path"] == "/v1/tenants/green_valley/_log"
    assert isinstance(access["duration_ms"], (int, float))


def test_rejected_requests_are_logged_without_a_tenant(client, logs):
    client.get("/v1/tenants/green_valley/_log", headers={"X-Request-ID": "t-2"})
    access = next(line for line in logs() if line["request_id"] == "t-2" and line["logger"] == "app.access")
    assert access["status"] == 401
    assert access["tenant"] is None


def test_api_key_never_logged(client, logs):
    client.get("/v1/tenants/green_valley/_log", headers={"X-Api-Key": GV_KEY})
    client.get("/v1/tenants/sunrise/_log", headers={"X-Api-Key": GV_KEY})
    assert logs(), "expected some log lines"
    assert all(GV_KEY not in str(line) for line in logs())


def test_non_json_body_is_422_problem(client):
    response = client.post("/v1/tenants/green_valley/_echo", content=b"not json",
                           headers={"X-Api-Key": GV_KEY, "Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.headers["content-type"].startswith(PROBLEM)


def test_unknown_route_is_404_problem(client):
    response = client.get("/nowhere")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith(PROBLEM)


def test_unexpected_error_is_500_problem_with_request_id_and_logged(client, logs):
    response = client.get("/v1/tenants/green_valley/_boom", headers={"X-Api-Key": GV_KEY, "X-Request-ID": "boom-1"})
    assert response.status_code == 500
    assert response.headers["content-type"].startswith(PROBLEM)
    assert response.headers["X-Request-ID"] == "boom-1"
    assert "secret internals" not in response.text and "Traceback" not in response.text
    error = next(line for line in logs() if line["request_id"] == "boom-1" and line["level"] == "ERROR")
    assert "RuntimeError: secret internals" in error["exception"]
    assert error["tenant"] == "green_valley"

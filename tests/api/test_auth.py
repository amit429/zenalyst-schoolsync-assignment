from tests.api.conftest import GV_KEY, SR_KEY

PROBLEM = "application/problem+json"


def assert_problem(response, status: int) -> dict:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith(PROBLEM)
    body = response.json()
    assert {"type", "title", "status", "detail"} <= body.keys()
    return body


def test_missing_key_is_401_problem(client):
    body = assert_problem(client.get("/v1/tenants/green_valley/_probe"), 401)
    assert body["type"].endswith("unauthorized")


def test_empty_key_is_401(client):
    assert_problem(client.get("/v1/tenants/green_valley/_probe", headers={"X-Api-Key": ""}), 401)


def test_unknown_key_is_401(client):
    assert_problem(client.get("/v1/tenants/green_valley/_probe", headers={"X-Api-Key": "guess"}), 401)


def test_missing_key_on_other_tenant_path_is_still_401(client):
    assert_problem(client.get("/v1/tenants/sunrise/_probe"), 401)


def test_other_tenants_path_is_404_problem(client):
    body = assert_problem(client.get("/v1/tenants/sunrise/_probe", headers={"X-Api-Key": GV_KEY}), 404)
    assert body["type"].endswith("not_found")


def test_nonexistent_tenant_path_looks_identical_to_another_tenants(client):
    other = client.get("/v1/tenants/sunrise/_probe", headers={"X-Api-Key": GV_KEY})
    nobody = client.get("/v1/tenants/nobody/_probe", headers={"X-Api-Key": GV_KEY})
    assert other.status_code == nobody.status_code == 404
    assert other.json() == nobody.json()


def test_cross_tenant_404_matches_an_unknown_route(client):
    # No difference between "exists but not yours" and "doesn't exist": nothing to probe.
    cross = client.get("/v1/tenants/sunrise/_probe", headers={"X-Api-Key": GV_KEY})
    missing = client.get("/v1/tenants/green_valley/no_such_route", headers={"X-Api-Key": GV_KEY})
    assert cross.json() == missing.json()


def test_own_tenant_reaches_endpoint_with_db_tenant_set(client):
    response = client.get("/v1/tenants/green_valley/_probe", headers={"X-Api-Key": GV_KEY})
    assert response.status_code == 200
    assert response.json() == {"tenant": "green_valley", "db_tenant": "green_valley"}


def test_each_key_only_opens_its_own_tenant(client):
    response = client.get("/v1/tenants/sunrise/_probe", headers={"X-Api-Key": SR_KEY})
    assert response.json() == {"tenant": "sunrise", "db_tenant": "sunrise"}
    assert client.get("/v1/tenants/green_valley/_probe", headers={"X-Api-Key": SR_KEY}).status_code == 404


def test_missing_key_on_an_unknown_tenant_route_is_401(client):
    # Auth comes before routing under /v1/tenants: without a key you can't learn which paths exist.
    assert_problem(client.get("/v1/tenants/green_valley/no_such_route"), 401)
    assert_problem(client.post("/v1/tenants/green_valley/datasets/x/whatever"), 401)


def test_unknown_tenant_route_with_a_valid_key_is_404(client):
    assert_problem(client.get("/v1/tenants/green_valley/no_such_route", headers={"X-Api-Key": GV_KEY}), 404)

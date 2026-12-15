# SchoolSync service. On a machine with only Python 3.11+ and PostgreSQL 16:
#   make setup migrate seed run     starts the service on http://localhost:8000
#   make test                       runs our unit, database and API tests, then the public tests
# Settings come from the environment. A local .env file (see .env.example) is loaded if present.

-include .env
export

PYTHON ?= python3
VENV   := .venv
BIN    := $(VENV)/bin

.PHONY: setup migrate seed run test test-unit test-db test-api test-public check-db-url check-test-db-url

setup:    ## create a virtual environment and install dependencies
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --quiet --upgrade pip
	$(BIN)/pip install --quiet -r requirements-dev.txt

migrate: check-db-url  ## create or upgrade every table the service needs (safe on an empty database)
	$(BIN)/alembic upgrade head

seed: check-db-url     ## load the term 1 raw rows (python seed/load_seed.py --term 2 loads term 2)
	$(BIN)/python seed/load_seed.py

run: check-db-url      ## start the API on http://localhost:8000
	$(BIN)/uvicorn --factory app.main:create_app --host 0.0.0.0 --port 8000 --no-access-log

test: test-unit test-db test-api test-public  ## run every test suite

test-unit:             ## pure-Python tests, no database needed
	$(BIN)/pytest tests/unit

test-db: check-test-db-url   ## tests against a real PostgreSQL (TEST_DATABASE_URL)
	$(BIN)/pytest tests/db

test-api: check-test-db-url  ## HTTP-level tests of the app (TEST_DATABASE_URL)
	$(BIN)/pytest tests/api

test-public: check-db-url    ## the given public tests, against a service started on DATABASE_URL
	$(BIN)/python scripts/run_public_tests.py

check-db-url:
	@test -n "$(DATABASE_URL)" || { echo "DATABASE_URL is not set (see .env.example)"; exit 1; }

check-test-db-url:
	@test -n "$(TEST_DATABASE_URL)" || { echo "TEST_DATABASE_URL is not set (see .env.example)"; exit 1; }

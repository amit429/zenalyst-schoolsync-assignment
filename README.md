# SchoolSync: schema registry and clean-table service

Schools send attendance and exam data in their own formats. An AI model suggests what each column means
and what type it is; some suggestions are quietly wrong. This service is the safety layer:

1. **checks** a suggestion against the real raw rows and decides `approved`, `needs_review` or `rejected`, with the numbers;
2. **saves** approved designs as immutable, numbered **versions**, recording what changed;
3. **builds** typed **clean tables** from the raw rows (every row loaded or rejected with a reason);
4. **checks joins** between clean tables for double counting;
5. *(bonus)* **activates** a version for readers without downtime, and **rolls back**.

The API contract is [`openapi.yaml`](openapi.yaml). Design decisions are in [`docs/adr/0001-architecture.md`](docs/adr/0001-architecture.md);
notes on the contract are in [`docs/openapi-notes.md`](docs/openapi-notes.md).

## Requirements

- Python 3.11 or later
- PostgreSQL 16: one database for the service, another for the tests
- No Docker, no other services

## Quick start

```bash
cp .env.example .env            # then edit the URLs if yours differ
make setup                      # .venv + dependencies
make migrate                    # create the service's tables (safe on an empty database)
make seed                       # load the term 1 raw rows (python seed/load_seed.py)
make run                        # http://localhost:8000
```

Settings come from environment variables; a local `.env` is read for convenience (real environment variables win).

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | *(required)* | The service database (holds `raw_records` and the service's tables) |
| `TEST_DATABASE_URL` | *(required for tests)* | A separate, empty database for the unit/database/API tests |
| `BASE_URL` | `http://localhost:8000` | Where the public tests look for a running service |
| `TENANTS_FILE` | `seed/tenants.json` | API key → school group map |
| `WORKER_THREADS` | `2` | Concurrent background builds |
| `BUILD_CLEANUP_GRACE_SECONDS` | `300` | How long a replaced clean table is kept for readers still using it |
| `DB_POOL_MAX_SIZE` | `20` | Database connection pool size |
| `LOG_LEVEL` | `INFO` | Log level (logs are JSON lines on stderr) |

## Using the API

Every request carries `X-Api-Key` (see `seed/tenants.json`); all paths start with `/v1/tenants/{tenant}`.

```bash
K="X-Api-Key: gv_live_7f3a9c51e2"; B=http://localhost:8000/v1/tenants/green_valley; J='Content-Type: application/json'

curl -s -X POST $B/suggestions -H "$K" -H "$J" -d @suggestions/term_1/green_valley_attendance.json  # approved, version 1
curl -s -X POST $B/datasets/attendance/builds -H "$K" -H "$J" -d '{"version": 1}'                    # 202 {"job_id": ...}
curl -s $B/jobs/<job_id> -H "$K"                                       # succeeded: 250000 received, 249875 loaded, 125 rejected
curl -s "$B/datasets/attendance/rows?limit=3" -H "$K"                  # typed rows + next_cursor
curl -s "$B/datasets/attendance/rejected?version=1&limit=3" -H "$K"    # what couldn't be loaded, and why

curl -s -X POST $B/suggestions -H "$K" -H "$J" -d @suggestions/term_1/green_valley_students.json     # needs_review
curl -s -X POST $B/suggestions/<suggestion_id>/approve -H "$K" -H "$J" \
     -d '{"columns": [{"source_name": "Roll_No", "type": "text"}, {"source_name": "Section", "part_of_id": true}]}'
```

Errors are `application/problem+json` (`type`, `title`, `status`, `detail`). Every response carries `X-Request-ID`
(send your own to correlate); every log line carries the request ID and the tenant.

## Tests

```bash
make test          # all of the below, in order
make test-unit     # pure rules: no database needed
make test-db       # against PostgreSQL (TEST_DATABASE_URL): casting parity, checks, builds, RLS, races, migrations
make test-api      # HTTP tests through the app (TEST_DATABASE_URL)
make test-public   # the given tests/public, against a service on DATABASE_URL (needs `make migrate seed`)
```

`make test-public` uses a service already answering at `BASE_URL` if there is one, otherwise it starts one on
port 8765 and stops it afterwards. To run the term 2 cycle: `python seed/load_seed.py --term 2`, then `make test-public`
again (term 1 tests are then skipped by design).

## How it's built

```
app/api/        HTTP only: routers, request schemas, the tenant dependency (one place decides the tenant)
app/services/   orchestration: transactions, locks, calling db + rules in order
app/rules/      pure decisions (no database): casting rules, checks, decisions, versions, joins, activation
app/db/         all SQL: raw-row access, compiled casting SQL, checks, builds, reads, repositories
app/worker.py   background build threads (the queue is a PostgreSQL table)
migrations/     Alembic, plain SQL; every tenant table gets row-level security
```

- **One casting definition, two outputs.** `rules/casting.py` defines each rule once; `db/cast_sql.py` compiles it to
  SQL, so checking a suggestion and building its table can never disagree. A parity test compares them value by value.
- **Set-based.** A check is one aggregate query; a build is one `INSERT … SELECT` in one transaction. Green Valley
  attendance (250,000 rows) builds in about 2 seconds.
- **Client text is never an identifier.** Column names from files are only ever string literals (JSON keys); clean
  tables are `clean.b_<n>` with columns named by `meaning`.
- **Tenancy in one place** (a FastAPI dependency) and enforced again by PostgreSQL row-level security, which fails
  closed. Another tenant's resources answer 404, never 403.
- **Nothing half-built is ever visible.** Builds happen in one transaction and swap a pointer; versions are immutable
  (a trigger refuses changes); activation switches pointer and view in one commit.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `DATABASE_URL is not set` | Copy `.env.example` to `.env`, or export the variables |
| `relation "raw_records" does not exist` | Run `make seed` (the seed loader creates it) |
| `relation "suggestions" does not exist` | Run `make migrate` |
| Startup warning "database role bypasses row-level security" | You connect as a superuser; isolation still holds through the explicit tenant filters, but use a normal role in production |
| Many public tests show SKIPPED | Expected: `term1` tests are skipped once term 2 is loaded, `term2` tests until it is |

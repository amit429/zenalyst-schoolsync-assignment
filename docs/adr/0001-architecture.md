# ADR 0001: Architecture of the SchoolSync service

**Status:** accepted · **Context:** Python 3.11+, FastAPI, PostgreSQL 16 only (no Docker, no extra services). The service
must never approve and build a wrong AI suggestion silently, must keep school groups apart, must not be harmed by hostile
names from client files, and must build 250k rows in under 60 seconds.

## Decisions

1. **Casting rules defined once, compiled to SQL.** `rules/casting.py` holds each rule as data (regexes, word lists, date
   layouts); `db/cast_sql.py` compiles it into SQL used by both the checks and the builds. Python decides (thresholds,
   decisions, change types, join safety); PostgreSQL counts. *Rejected:* Python checks + separate SQL builds (two
   implementations drift: silent wrong data); all-SQL rules (untestable without a database).
2. **psycopg 3 + `psycopg.sql`, Alembic with plain-SQL migrations, sync endpoints.** The hard parts are runtime-shaped
   tables, which an ORM can't model. Compiled queries embed client strings as escaped literals and run without
   parameters, because psycopg would read `%s` inside a literal as a placeholder. *Rejected:* SQLAlchemy ORM/Core; async (the
   work happens in PostgreSQL).
3. **Versions are JSONB snapshots, identified by a hash of the normalised design** (AI confidence, column order and
   `empty_values` order ignored), immutable by trigger. *Rejected:* per-column tables, diff chains.
4. **One typed table per build, `clean.b_<n>`, columns named by meaning,** plus a per-version pointer. No identifier ever
   contains client text; versions coexist; a rebuild is "build aside, move the pointer". *Rejected:* one JSONB table
   (not typed), per-tenant readable names (63-byte limit, sanitising).
5. **The queue is a PostgreSQL table,** claimed with `FOR UPDATE SKIP LOCKED` by worker threads in the service. One row =
   one job = one build = one table. Builders hold a per-version session advisory lock: same-version builds take turns and
   startup recovery can tell live builds (another process) from interrupted ones. *Rejected:* `BackgroundTasks`
   (state lost on restart), in-memory executor.
6. **Transactions:** suggestion check→compare→save under a per-dataset advisory lock; each build is one REPEATABLE READ
   transaction (CREATE TABLE included, so failures leave nothing); the pointer only moves forward; replaced tables are
   dropped after a grace period so in-flight readers finish.
7. **Keyset paging with opaque cursors pinned to version and build;** rows are serialised to JSON by PostgreSQL (exact
   decimals, ISO dates). *Rejected:* offset paging.
8. **Bonus:** an `active_versions` pointer plus a stable view `t_<tenant>.<dataset>`, switched together in one transaction
   after verifying no lost rows and equal numeric totals (exact `numeric`, rows matched by raw id).
9. **Tenancy:** one dependency maps the key to a tenant (401 / 404 before any query) and opens a transaction tagged with
   the tenant; PostgreSQL row-level security on every service table fails closed. `raw_records` can't carry RLS, so one
   module reads it. Explicit tenant filters stay in every query because superusers bypass RLS.

## Consequences and production notes

- **50 school groups:** tables are per build, not per tenant; superseded builds are cleaned up, so the count stays in the
  low thousands. Next step at much larger scale: partitioned tables per dataset shape.
- **Files 10× bigger:** checks and builds stay single set-based statements; the data never enters Python. Watch the
  window sort for duplicate IDs (`work_mem`) and consider `COPY`-based staging; builds scale with workers.
- **Production queue:** the same claim loop in a separate worker process, or a managed queue (SQS, Celery/Redis), when
  builds must scale independently of the API.
- **Costs accepted:** a wrong HTTP method under `/v1/tenants/…` answers 404 (auth-before-routing catch-all); designs are
  capped at 100 columns (PostgreSQL's 1664-column select limit).

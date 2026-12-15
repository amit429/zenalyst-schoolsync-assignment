# Notes on openapi.yaml

What I would change or clarify in the contract, and the assumptions I made where it is silent.

## Would change
1. **Add `GET /datasets/{dataset}/active`** (active version + history). Today a client can only learn the active version
   by reading rows without `?version`.
2. **Approval body optional.** Every `Approval` field is optional but the body is `required: true`. I accept a missing
   body as "approve as is".
3. **Job progress.** `Job` has a `status` but no progress measure; a `rows_processed` or phase field would help long builds.
4. **Document `422 invalid_cursor`** and the `limit` bounds behaviour (I return 422 outside 1–1000 rather than clamping).
5. **Row identity.** `source_file` + `source_row` isn't guaranteed unique in `raw_records`; the contract orders by them
   alone. I break ties by the raw row id.
6. **Integers.** The integer rule has no size limit; I store `bigint` and treat values beyond its range as `cannot_convert`.
7. **`DD-Mon-YYYY` case.** "Exactly" is ambiguous for month names; I accept any letter case (`Jul`, `JUL`, `jul`).

## Assumptions where the contract is silent
| Topic | What the service does |
|---|---|
| Approving a `rejected` suggestion | 409 `not_reviewable` (a missing column can't be fixed by an override) |
| Override naming a column not in the suggestion | 422 |
| Malformed suggestion / job id | 404, same as unknown |
| `/rows` before anything is built | 409 `not_built` |
| First activation (nothing active) | no safety comparison: nothing to compare against |
| Rollback with no earlier active version | 409 `nothing_to_roll_back` |
| Unknown path under `/v1/tenants/{tenant}` | 401 without a valid key, otherwise 404 (wrong methods too) |
| More than 100 suggested columns | 422 (PostgreSQL select-list limit) |
| Extra endpoint | `GET /healthz` (no auth) for readiness checks |
| Stable view name | `t_<tenant>.<dataset>` (prefixed so no tenant can collide with built-in schemas) |

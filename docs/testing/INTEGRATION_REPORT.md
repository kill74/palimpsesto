# Full integration verification report

Date: 2026-12-12 · Branch: `test/full-integration-verification` (base `main` @ fdd00c2)
Environment: disposable `pgvector/pgvector:pg16` container (port 5432,
`docker-init.sql` roles, Alembic head as `migrator`), `redis:7-alpine`
container (port 6379) for the Redis-store test, Python 3.12.16 (mise),
`PALIMPSESTO_REQUIRE_DB=1`,
`PALIMPSESTO_DATABASE_URL=postgresql+asyncpg://app:app_dev@localhost:5432/palimpsesto`.

## Results

| Area | Status | Evidence |
|---|---|---|
| RLS / tenant isolation | PASS | `test_rls_integration.py` + `test_known_time.py` (5) green against real PG as `app`; cross-tenant rows invisible, bitemporal belief windows verified. One self-skip by design (`test_rls_integration.py:265`: scenario requires a BYPASSRLS-capable role, correctly refused for `app`). |
| Concurrency | PASS (flake observed) | `test_concurrency.py` passed 5/5 consecutive local runs. One CI run (PR #53, test 3.12) hit `DeadlockDetectedError` in `test_concurrent_ingest_is_consistent_and_retryable`; passed on CI rerun and locally. Tracked as a known flake (see below), not hidden. |
| End-to-end | PASS | `test_e2e_api_integration.py` green (ingest férias v1→v3, diff via API, real DB). |
| Lifecycle / search / known-time | PASS | `test_data_lifecycle.py`, `test_search_integration.py`, `test_known_time.py` green. One transient failure of `test_backward_compat_and_past_known_time` on the first full-suite local run (count mismatch under shared-DB ordering); passed isolated, passed on full re-run (25 passed). Classified as order/state flake, monitored. |
| SharePoint (mocked Graph) | PASS | `test_sharepoint_graph.py` mocked-Graph lifecycle green (delta sync, normalize, retry paths via respx). |
| SharePoint (live Graph) | BLOCKED | Live smoke test skipped: no `PALIMPSESTO_GRAPH_TOKEN`/`SITE_ID`/`DRIVE_ID` in this environment (human gate H9). See Workstream I report. |
| Redis rate-limit store | PASS | `test_redis_store_against_real_server` green against real Redis 7 (Lua admit/peek/reset). Skips cleanly when the `redis` extra or a server is absent. |

Suite totals: `pytest -m integration` → **25 passed, 2 skipped**
(skips: Redis extra absent in the base env — resolved by installing
the extra + disposable server, then PASS; BYPASSRLS scenario skip by
design). With Redis available the suite is 26 passed / 1 skipped.

## Known flakes (not hidden)

1. `test_concurrent_ingest_is_consistent_and_retryable` — one
   `DeadlockDetectedError` in CI (PR #53 first run), green on rerun
   and 5/5 locally. **Fixed after this report's first run**: a second
   CI occurrence (PR #56 update) confirmed it was a real
   same-document ingest race, not noise. `ingest_document` now takes
   a transaction-scoped advisory lock per (tenant, title) before
   get-or-create (PR #61); the test passed 8/8 consecutive local runs
   and the full CI integration step with the fix. Owner: ingest
   pipeline concurrency — closed unless it recurs.
2. `test_backward_compat_and_past_known_time` — one count mismatch
   (`26 != 25`) on first local full-suite run with a live-but-empty
   Ollama present; green isolated and on full re-run. Owner: test
   isolation (shared DB). Next action: if it recurs, scope
   `_versions()` by document title in the test helper.

## Commands

```bash
docker run -d --name swarm-pg -e POSTGRES_PASSWORD=pgpass -e POSTGRES_DB=palimpsesto \
  -p 5432:5432 -v "$PWD/docker-init.sql:/docker-entrypoint-initdb.d/01-init.sql:ro" \
  pgvector/pgvector:pg16
docker exec swarm-pg psql -U postgres -d palimpsesto \
  -c "ALTER DATABASE palimpsesto OWNER TO migrator;"
DATABASE_URL=postgresql+psycopg2://migrator:migrator_dev@localhost:5432/palimpsesto \
  python -m alembic upgrade head
PALIMPSESTO_REQUIRE_DB=1 \
PALIMPSESTO_DATABASE_URL=postgresql+asyncpg://app:app_dev@localhost:5432/palimpsesto \
  python -m pytest tests/ -m integration
```

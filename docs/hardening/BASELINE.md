# Baseline — Production Hardening

**Date:** 2026-12-04 · **Commit:** `3320049` (main, post-v0.1.3) · **Python:** 3.15.2 (local) / 3.12 (CI)

All results below are copied from commands actually run on this date. No figures are estimated.

## Commands and results

### `make lint`
```
ruff check src/ tests/ benchmark/
All checks passed!
```
**Result: PASS**

### `mypy --strict src/`
```
pyproject.toml: note: unused section(s): module = ['alembic.*', 'pypdf.*', 'uvicorn.*']
Success: no issues found in 40 source files
```
**Result: PASS** (note: 3 mypy override sections unused — cosmetic, no action taken)

### `make test` (full suite, single process, Postgres up)
```
304 passed, 4 warnings in 4.10s
```
**Result: PASS** — 304 tests, 0 skipped.

### `make test-integration`
```
tests/test_e2e_api_integration.py::test_e2e_ferias_v1_v3_diff_via_api PASSED
tests/test_search_integration.py::test_bm25_search_returns_results PASSED
2 passed, 302 deselected in 1.23s
```
**Result: PASS**

### `make test-cov`
```
TOTAL            2630    750    71%
304 passed, 5 warnings in 2.09s
```
**Result: PASS** — coverage **71%** (statements covered 1880/2630). `fail_under = 65` in `pyproject.toml`.

### `pip-audit --skip-editable`
```
No known vulnerabilities found
Name        Skip Reason
----------- -------------------------------
palimpsesto distribution marked as editable
```
**Result: PASS with known gap** — the project's own distribution is skipped (editable install). This is audit item "pip-audit `palimpsesto` skip"; to be closed in **WP2.7**.

### `bandit -r src/ -ll`
```
Total issues (by severity):
        Undefined: 0
        Low: 1
        Medium: 0
        High: 0
Total issues (by confidence):
        High: 1
Files skipped (0)
exit=0
```
**Result: PASS** — 0 Medium, 0 High (matches audit expectation). The single Low finding is `B110 try_except_pass` at `src/palimpsesto/llm/nli_transformers.py:69` (confidence High); it does not gate `-ll`.

## Comparison with audit expectations

| Expectation (brief §1) | Measured | Difference |
|---|---|---|
| 298+ tests passing | **304 passed, 0 skipped** | Higher: +1 BM25 bind regression test, +1 BM25 integration test, +3 CLI tests enabled with a real DB-availability guard (v0.1.3 work) |
| coverage ~68% | **71%** | Higher, same cause |
| bandit Medium:0 High:0 | **Medium:0, High:0** (Low:1) | Confirmed; Low:1 documented above |
| pip-audit clean | Clean, but `palimpsesto` skipped | Known gap → WP2.7 |

## Notes / observations

- `make test` (all tests in one pytest process) passed with Postgres up on this date. Earlier sessions observed an event-loop conflict (`Future attached to a different loop`) when integration tests mixed with unit tests in one process; it did **not** reproduce in this baseline run. CI runs unit and integration in separate pytest processes as a precaution (`.github/workflows/ci.yml`).
- 4 pytest warnings: `RuntimeWarning: coroutine 'AsyncMockMixin._execute_mock_call' was never awaited` from `src/palimpsesto/ingest/pipeline.py:204` (mock-related, pre-existing).
- Environment for this baseline: Postgres `pgvector/pgvector:pg16` in Docker (compose service `db`), migrations at head (`001`, `002`).
- The readiness document currently lives at repo root (`PRODUCTION_READINESS.md`); brief §7 refers to `docs/PRODUCTION_READINESS.md`. Path will be reconciled in WP11.

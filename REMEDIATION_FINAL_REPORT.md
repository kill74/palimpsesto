# Remediation Final Report — Performance, Cleanup & Verification

Date: 2026-12-12 · Primary branch: `main`
Integrated commit (before this report): `d9a7a98` (merge of PR #59)

## Executive summary

All planned workstreams were executed on isolated branches, pushed,
reviewed through GitHub PRs with the required `test (3.12)` check
green, and merged into `main` in dependency order. The integrated
tree passes the full unit suite at 100% line+branch coverage, the
full integration suite against real PostgreSQL + Redis, mutation
testing above its floor, bounded load/soak, and live Ollama +
Transformers verification. Microsoft Graph live verification is
**BLOCKED** (no tenant credentials in this environment) and recorded
as such everywhere — never as a pass.

## What was implemented

- **Perf wave (PR #52)**: retrieval SQL (MATERIALIZED tsquery,
  deferred hybrid distance, folded provenance), shared
  `httpx.AsyncClient`, batched + streamed embeddings, DOCX style-id
  fast path, blocked-matmul candidate scoring, greedy sentence
  packing, lazy/vectorized align, classify fast paths, UNION-ALL
  counts, batched retention deletes, incremental rate-limiter sweep.
  orjson was **removed** after CI pip-audit flagged unpatched
  heap-overflow advisories in `orjson.dumps()`
  (PYSEC-2026-4403..4406) affecting exactly our export shape.
- **Legacy cleanup (PR #53)**: removed dead `_compare_sections`,
  `_meaning_changed`, `_calculate_similarity`,
  `_similarity_from_texts` and dual-vocabulary summary counting.
- **Connection pooling (PR #54)**: `/search` and `/ask` commit the
  empty read transaction before embedding HTTP, embed via
  `embed_query`, rebind the RLS GUC, and pass a validated precomputed
  vector into retrieval — slow providers no longer pin pooled
  connections.
- **Pure-ASGI rate limiter (PR #55)**: replaced `BaseHTTPMiddleware`
  with a pure ASGI callable after measurement showed ~2× throughput
  and elimination of the p99 tail collapse.
- **ANN benchmark (PR #56)**: real bge-m3 embeddings, exact vs
  HNSW/IVFFlat recall/latency — decision documented, **not shipped**
  (see below).
- **Deadlock fix (PR #61)**: discovered via two CI flakes in
  concurrent ingest; same-document ingests now serialize on a
  PostgreSQL transaction-scoped advisory lock.
- **Test/verification workstreams (PRs #57, #58, #60, #59)**:
  integration report, mutation hardening, load/soak harness +
  before/after numbers, live-provider harness + report.

## What was removed

- Dead legacy analyzer methods and their tests (PR #53).
- orjson dependency (security advisories, no fixed release).
- Dead code in candidate scoring (unreachable matvec branches after
  the blocked-matmul fast path).
- `BaseHTTPMiddleware` wrapping in the rate limiter (PR #55).

## What was deliberately not implemented

- **ANN indexes**: HNSW recall@10 was 1.000 on the benchmark corpus
  at ~9× exact speed, but the corpus is template-generated
  (optimistic recall), the belief-first production SQL shape cannot
  use an index without a candidate-first rewrite, and tenant/belief
  filtered recall is unmeasured. Decision + gate criteria:
  `docs/perf/ann-decision.md`. Exact search unchanged.
- **Multi-hour soak / production load**: harness is bounded
  (burst + 15 s sustained); longer soak is future work.
- **Live Graph verification**: BLOCKED, needs tenant credentials
  (human gate H9).

## Git delivery

Primary branch `main` (protected: required check `test (3.12)`,
strict up-to-date, admins enforced). No force-pushes; all
integration via merge-commit PRs.

| PR | Branch | Merge commit |
|---|---|---|
| #52 | `perf/swarm-optimization` | `fdd00c2` |
| #53 | `refactor/remove-legacy-analyzer` | `88d8069` |
| #54 | `fix/embedding-db-connection-pooling` | `9a88fdb` |
| #55 | `perf/asgi-rate-limiter` | `7799535` |
| #61 | `fix/concurrent-ingest-deadlock` | `dc90873` |
| #60 | `test/load-and-soak` | `bcbf64c` |
| #56 | `perf/ann-index-benchmarks` | `9e9031f` |
| #57 | `test/full-integration-verification` | `ba94597` |
| #58 | `test/mutation-coverage` | `9abbacd` |
| #59 | `test/live-provider-integrations` | `d9a7a98` |

Every branch was pushed to `origin`, every PR's required checks
passed (including docs/data-gates/docker) before merge, and
strict-branch updates (merge `main` into the PR branch + re-run CI)
were applied where GitHub required them. No uncommitted changes
remain (report branch excepted until this file merges).

## Performance results

Methodology and full tables live in the linked reports; headline
before→after (same machine/interpreter per pair):

| Area | Before | After | Evidence |
|---|---|---|---|
| Retrieval BM25 (generic plan, 10k) | 37.3 ms | 7.4 ms | `docs/perf/` perf-wave notes (PR #52) |
| Hybrid search (10k) | 70.4 ms | ~55 ms | PR #52 |
| Align 50×50 (bench) | 1.547 ms | 0.611 ms | `docs/perf/bench.md` |
| change_kind 1 MB (bench) | 334 ms | 254 ms | `docs/perf/bench.md` |
| Rate limiter throughput (ASGI transport) | 3700–4900 rps, p99 32–35 ms @50 | 7200–8000 rps, p99 ~0.2 ms | `docs/perf/ratelimit-asgi-benchmark.md` |
| Pool occupancy, 30-concurrent burst @5 conns | avg 4.836/5, p50 1283 ms | avg 0.575/5, p50 365 ms | `docs/testing/LOAD_REPORT.md` |
| ANN (3k chunks, bge-m3) | exact 4.91 ms | HNSW recall 1.000 @0.52 ms — **not shipped** | `docs/perf/ann-benchmark.md` |

## Test results

Final verification executed on the integrated `main` tree
(2026-12-12, disposable PG16 + Redis 7 + local Ollama):

| Suite | Status | Evidence |
|---|---|---|
| Unit | PASS | 1628 passed, 6 skipped, **100.00% line+branch coverage**; ruff/mypy-strict (pipeline; see note)/pydoclint/interrogate clean |
| RLS | PASS | `test_rls_integration` + known-time green as `app` (1 by-design BYPASSRLS skip) |
| Concurrency | PASS | `test_concurrency` green; deadlock root-caused and fixed (advisory lock, PR #61), 8/8 local + CI green |
| E2E | PASS | `test_e2e_api_integration` green |
| SharePoint | PASS / BLOCKED | Mocked-Graph lifecycle PASS; live Graph BLOCKED (no credentials, H9) |
| Mutation | PASS | 78.08% (260 killed / 73 survived), above the 77% floor; survivors classified equivalent in `docs/testing/MUTATION_REPORT.md` |
| Load | PASS | Bounded harness: burst + 15 s sustained + recovery, 0 errors (`docs/testing/LOAD_REPORT.md`) |
| Soak | NOT RUN | 15 s sustained only; multi-hour soak not executed — see Outstanding |
| Ollama | PASS | Real local server: bge-m3 embed 1024-d, qwen2.5:0.5b generate, dead-port `LLMError` (`docs/testing/LIVE_PROVIDERS_REPORT.md`) |
| Transformers | PASS | mDeBERTa-xnli on CPU: entailment 0.980, `nli_status=ok` (transformers 4.57.6) |
| Microsoft Graph | BLOCKED | No `PALIMPSESTO_GRAPH_*` credentials in env (H9) |

Note on mypy: with the `nli` extra installed locally, mypy reports
one pre-existing untyped-call in `nli_transformers.py` (transformers
stubs); CI (extra not installed) is clean. Flagged for the owners
below rather than hidden.

## Outstanding issues

| Issue | Owner | Recommended next action |
|---|---|---|
| Live Microsoft Graph verification (H9) | Human/ops (tenant credentials) | Provide tokens in a test tenant; run `scripts/check_live_providers.py` + SharePoint sync smoke |
| ANN adoption gate | Retrieval owner | Re-run `scripts/bench_ann.py` on a production-like ≥50k corpus incl. filtered recall; ship HNSW via migration only if filtered recall@10 ≥ 0.99 |
| Multi-hour soak | Platform owner | Extend `scripts/load_test.py` durations in a staging env; watch pool/RSS drift |
| transformers 5.x compatibility | LLM owner | Verify `nli_transformers.py` on transformers 5.x before allowing it (pinned `transformers>=4.40.0,<5` in the `nli` extra; verified on 4.57.6) |
| mypy untyped-call with transformers stubs installed | LLM owner | Fixed: `cast(Any, AutoTokenizer).from_pretrained(...)` — clean with the extra installed or absent (no unused-ignore trap) |
| Generate-model live check used qwen2.5:0.5b, not production qwen2.5:14b | LLM owner | Pull 14b in a GPU/staging env and re-run `check_live_providers.py`, or accept transport-level evidence |
| Known-time test-order flake (1 local occurrence, unreproduced since) | Test owner | If it recurs, scope `_versions()` by title in `test_known_time.py` |
| Readiness human gates (OIDC/TLS/restore-drill/etc.) | Human verifiers | `make readiness` — 10 NOT_VERIFIED gates remain human/external by design |

No other unexplained outstanding work: every workstream above was
executed, merged, and its evidence committed.

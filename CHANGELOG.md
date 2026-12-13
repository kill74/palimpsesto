# Changelog

All notable changes. Conventional Commits. Semantic Versioning.

## [Unreleased]

### Added
- **Migration `013_eval_runs_tenant` is included: run `alembic upgrade head` when deploying.** `eval_runs` gains `tenant_id` (backfilled `default`, RLS `tenant_isolation` policy, `(tenant_id, created_at)` index — resolves `docs/QUESTIONS.md` Q7); tenant export/erasure now cover eval runs.
- `known_as_of` on the remaining temporal reads (ADR 0003): `/diff` GET+POST (belief-scoped version resolution; omitted = legacy), `/contradictions` list (`created_at <= T`), `/supersedes/suggestions` (both-rows-believed post-filter). All validate like `/search` (422 naive/future).
- `GET /documents/{id}/timeline` (reader): versions with valid+known intervals, status and supersession — projection behind the UI timeline view.
- Multipart upload `POST /documents/{id}/versions/upload` (editor): streamed to the tenant incoming root under the existing size cap, then the normal pipeline; UI gains drag-and-drop ingest, a timeline visualization and a side-by-side diff viewer.
- HTML ingestion (`.html`/`.htm`) via a stdlib `html.parser` extractor (headings → sections; script/style/title skipped); no new dependency.
- CLI `palimpsesto documents list|show|timeline`; lifecycle audit rows (`version.revoked`/`version.reactivated`, actor = principal/`cli`) and matching webhook events in the pipeline transitions.
- Date-based diff: `/diff` (GET+POST) and `palimpsesto diff` accept `--as-of-a`/`--as-of-b` dates instead of version numbers (resolved by stored valid interval, deterministic latest-`valid_from` tie-break, `revogada` excluded in date mode; ADR 0003 addendum).
- Evidence packs: `POST /evidence` returns a hash-sealed source bundle (full excerpts, per-chunk SHA-256, version `content_hash`, whole-pack `pack_sha256`); `scripts/verify_evidence_pack.py` re-verifies a pack offline against the DB and retained snapshots (missing snapshot = SKIP, tampering = FAIL).
- Watch-folder ingest: `palimpsesto watch <folder> --doc <title> --valid-from <date>` polls for new/changed supported files and ingests only signatures stable across two polls (partial-write safe), with per-file failure retry.
- Operator-driven `revogada` lifecycle (resolves `docs/QUESTIONS.md` Q2): `POST /documents/{id}/versions/{vid}/revoke` and `.../reactivate` (editor role, 409 on invalid transitions, revoke idempotent) plus `palimpsesto versions revoke|reactivate <title> --version <n>`. Revocation is status-only (`valid_to`/knowledge interval untouched, so reactivation is lossless); only `agendada`/`vigente` can be revoked, `substituida` is terminal, and reactivation restores the date-derived status via the shared `ingest/states.py` derivation. Ingestion closing a revoked predecessor no longer overwrites `revogada` with `substituida`.

## [0.5.0] — 2026-12-12

**NOT production ready.** B8 / Phase 4 remains HUMAN-BLOCKED: 0/40 `human_verified` (unchanged). Theme: **three-wave swarm audit + verification + 100% coverage** — six audit agents, three adversarial verification agents, and six coverage agents worked the tree area by area; every confirmed defect is fixed and the suite now enforces **100% line+branch coverage** (`fail_under=100`). **Migration `012_tenant_fk_privileges` is included: run `alembic upgrade head` when deploying** (composite tenant FKs, privilege revokes, uniqueness backstops; pre-existing duplicates/cross-tenant rows are cleaned transactionally).

### Added
- Migration `012_tenant_fk_privileges`: composite `(tenant_id, parent_id)` FKs (child rows can no longer diverge cross-tenant), `TRUNCATE/REFERENCES/TRIGGER` + sequence-UPDATE revokes for `app` (TRUNCATE bypassed RLS), statement-level audit-log TRUNCATE trigger, uniqueness backstops (`chunks(version_id, position)`, `document_versions(document_id, content_hash)`, canonical contradiction pair order + partial unique index over open pairs incl. NULL modes, `(tenant_id, source_uri)`), duplicate-check cleanup.
- Coverage suites `tests/test_cov_*.py` (~460 tests) bringing every module to 100% line+branch; `tests/test_swarm_regressions.py` pins the audit fixes.
- `PALIMPSESTO_REQUIRE_DB=1` strict mode for integration tests (fail instead of skip when the DB is required).
- Graph settings (`PALIMPSESTO_GRAPH_*`, `PALIMPSESTO_SECRETS_DIR`) are now declared settings: accepted from `.env` like every other variable instead of crashing import.

### Changed (breaking-ish)
- **Admin tenant binding enforced in all auth modes:** admin data routes require body tenant == principal tenant (previously OIDC-only; non-OIDC operators now scope via `default_tenant`).
- **`embedding_dim` pinned to 1024** at startup (the `chunks.embedding` column is fixed-width; other values previously failed late at the PG flush).
- **Tenant claims validated** (single safe segment, no traversal) at OIDC principal construction and on `default_tenant`; ingest roots bind to the exact tenant segment (symlink hops rejected).
- **SharePoint sync:** folders/unsupported types are skipped with keys recorded, versions ingest oldest-first, permanent per-item failures dead-letter instead of wedging the delta token, tombstones delete the mapped local document, unparseable timestamps are quarantined (fixed sentinel, never fabricated "now").
- **Contradiction persistence:** pairs are stored in canonical `(low, high)` order with directional NLI fields swapped to match; `signals` stored as a JSON array (not a double-encoded string).
- **Snapshot purge deferred to after-commit** (savepoint-aware): a rolled-back erasure no longer deletes snapshot files its DB rows still point at.
- Empty/zero-chunk documents are rejected at ingest instead of replacing the current belief with a 0-chunk version; `ingest_folder` attempts every file, then raises naming failures (CLI commits successes, then exits nonzero).
- Docker runtime image ships only `.[ratelimit]` deps (no dev tooling, no tests/benchmarks); tests run in a separate `test` stage. Production compose unpublishes db/ollama, requires `POSTGRES_PASSWORD`, and takes the database URL from the secret file only.

### Fixed
- **Retrieval:** explicitly expiring documents no longer match at every future `as_of` (`eff_valid_to` honors stored ends without a successor; revogada successors excluded); tsquery tokenization splits on punctuation while keeping dot-decimals as single PG float lexemes; deterministic tie-breakers in all ranking SQL; NaN/inf embedding and parameter validation (`hybrid_alpha`, `top_k`, `min_score`).
- **Temporal classification:** equivalent date formats and PT/EN thousands separators canonicalize equal (no more false `alterada_no_significado`/score-1.0 numeric conflicts); indefinite articles are no longer numerals; negation accent folding; word-boundary distinguishing keywords; signed numbers captured.
- **Contradictions:** knowledge-closed versions no longer generate stale candidates; historical scans mirror retrieval's belief reconstruction; duplicated error pairs no longer misalign the NLI batch (was: wrong verdicts + `IndexError`); cache keys no longer round threshold/similarity.
- **API:** `GET /contradictions` 500 on any matching row fixed; list `total` no longer counts other tenants; review attribution comes from the principal (client `reviewed_by` ignored) with compare-and-swap transitions (409 on concurrent reviews); non-ASCII API/metrics keys authenticate instead of 500ing; malformed OIDC role claims fail closed with 401; `/ask` releases its DB connection before the LLM call; diff/supersedes backend failures map to 503; unbounded integer params (incl. pagination `skip`) are clean 422s.
- **DB/session:** tenant listener covers subquery/`exists()`/compound selects and bulk UPDATE/DELETE; explicit foreign-tenant inserts are overwritten to the session tenant; SQLite connections enforce FK cascades; RLS GUC is rebound after manual commit/rollback (`rebind_rls_tenant`); `verify_rls_binding` checks ENABLE+FORCE, policy GUC expressions, and extra permissive policies; `get_sync_engine` maps asyncpg→psycopg2 (bare URLs resolved to absent psycopg3).
- **Ingest/parsing:** chunking no longer drops spans when overlap < word-boundary trim; DOCX tables (incl. nested) parsed instead of silently dropped; DOCX decompressed-size + PDF page/character caps (zip-bomb bounds); cp1252/BOM text decoding; markdown fence run-length tracking; OCR empty-output rejected on the PDF path with a pre-render pixel guard; PDF provenance stamped from the body's first page; source-file TOCTOU signature checks + snapshot hash verification; snapshot path-traversal validation and filename truncation.
- **LLM/CLI/config:** CLI `search` and `contradictions list` work against the real route functions (explicit params instead of FastAPI `Query` defaults); Rich markup in document text can no longer crash/mangle output; export writes via temp-file + rename (failures never truncate a previous export); NaN/malformed NLI payloads degrade to `unavailable` never confident verdicts; prompt-delimiter neutralization in NLI/generation contexts; `repr(Settings)` no longer exposes secrets; production rejects weak (<32-char) and duplicate credentials, treats `staging` as production, and fails fast at app construction.
- **Gates/CI:** B8 gate counts only distinct, cross-matched, human-verified pairs (synthetic/duplicate/label-mismatch copies no longer pass); OIDC verifier selects JWKS keys by `kid` and requires a token; eval CLIs exit nonzero when blocked; readiness record unions declared gates and merges subset records; nightly restore drill propagates failures (`pipefail`); release workflow mirrors CI gates and verifies tag == `__version__` without importing the package.

### Tests
- **1566 unit tests passed, 6 skipped** at 100% line+branch coverage (unit-only measurement; PG integration suite: 25 passed under `PALIMPSESTO_REQUIRE_DB=1`), up from 996 at 0.4.0. Release verification (Postgres migrations + integration tests) runs in CI before publish, as in 0.3.0/0.4.0.


## [0.4.0] — 2026-12-10

**NOT production ready.** B8 / Phase 4 remains HUMAN-BLOCKED: 0/40 `human_verified` (unchanged). Theme: **scale + production hardening**, implemented by a three-agent swarm (retrieval, production hardening, ingest) with independent slice verification. **Migration `011_tenant_known_index` is included: run `alembic upgrade head` when deploying.**

### Added
- Migration `011_tenant_known_index`: `(tenant_id, known_from)` index serving the retrieval belief CTE, which now runs inside the ranking SQL.
- Scoped read-only API key (`PALIMPSESTO_API_KEY_READER`): authenticates as a default-tenant **reader** principal, distinct from the admin `PALIMPSESTO_API_KEY`.
- Optional `/metrics` credential (`PALIMPSESTO_METRICS_API_KEY`): when set, scrapes require a matching `X-API-Key`/`Bearer` header.
- Ingest size bound (`PALIMPSESTO_MAX_INGEST_BYTES`, default 50 MiB): oversize sources are rejected before parsing.

### Changed (breaking-ish)
- **Retrieval executes in the database.** The belief CTE (knowledge window + effective-validity incl. the future-successor cap) now runs inside BM25/vector/hybrid ranking SQL; searches no longer materialize every valid version in Python or push giant `ANY(:version_ids)` arrays. Hybrid ranking is two-branch (vector top-K ∪ BM25 top-K, blended in SQL) — chunks outside the top-`cand_limit` (≥100, ≤1000 per branch) in *both* branches can no longer surface via blend score. PG plan gains are expected (index-served vector ordering) but were not measured here (no local Postgres; CI/release verification runs them).
- **API ingest paths are tenant-scoped:** `file_path` must now resolve under `data/<tenant>/incoming/`. Files at the data root, in other tenants' trees, or in the snapshots tree are rejected with 400. CLI ingest (operator-local path) is unaffected. Stage API files accordingly, e.g. `data/default/incoming/<file>` when auth is disabled.
- **Snapshots are tenant-prefixed:** new layout `snapshots/<tenant>/<document_id>/v<n>/<hash12>-<name>`. Existing DB `raw_path` values (absolute) keep pointing at pre-0.4.0 files; the snapshot *helpers* resolve the new layout only (no data migration provided).
- **Production configuration is stricter:** production now also requires `PALIMPSESTO_REQUIRE_RLS=true`, enabled rate limiting, and a metrics API key when metrics are exposed. `PALIMPSESTO_ENVIRONMENT` is a normalized literal (`development`/`production`/`staging`, `prod` alias accepted, case/whitespace-insensitive); unknown values now fail startup validation.
- **JWKS hardening:** JWKS URLs must be HTTPS (loopback exceptions for local development), and cached keys are no longer served stale indefinitely after refresh failures (`PALIMPSESTO_OIDC_JWKS_MAX_STALE_SECONDS`, default 24h; `0` fails closed immediately).

### Fixed
- **Production startup was impossible with a normal Postgres URL:** the dev-password tripwire substring-matched `"postgres"` against the whole DSN (matching the `postgresql` scheme itself); it now inspects only the password component.
- **Ingest resource bounds:** the live PDF OCR path now enforces the existing `MAX_PAGES` / `MAX_IMAGE_BYTES` caps (previously only the unused `ocr_pages` helper had them), and oversize sources are rejected before parsing instead of being read/rendered whole into memory.
- **Sync-state races:** `DbSyncState` creation is savepoint-guarded against concurrent creators; per-item state lookups are cached instead of 3 SELECTs + whole-JSONB copy per item.

### Performance
- Retrieval request overhead no longer scales with the number of valid versions (no Python-side fetchall of the belief set; enrichment fetches only returned version IDs).
- SharePoint sync-state reads/writes are O(1) queries per sync run instead of per item.

### Tests
- 996 unit tests passing locally (7 skipped), up from 950 in 0.3.0; retrieval, auth-config, and ingest suites grew discriminating tests for the new SQL, tenant paths, caps, and fail-fast rules. Release verification (Postgres migrations + integration tests) runs in CI before publish, as in 0.3.0.

## [0.3.0] — 2026-12-10

**NOT production ready.** B8 / Phase 4 remains HUMAN-BLOCKED: 0/40 `human_verified` (unchanged from 0.2.0). This release is the cumulative result of multi-agent audit sweeps (bugs/leaks/performance/security), an independent verification swarm, a documentation pass, and a final validation sweep. **Migration `010_contradiction_indexes` is included: run `alembic upgrade head` when deploying.**

### Added
- Migration `010_contradiction_indexes`: `(chunk_a_id, status)`, `(chunk_b_id, status)`, `(tenant_id, status, created_at)` indexes backing the `/ask` contradiction warnings and the contradiction list (previously sequential scans).
- `tests/test_audit_regressions.py`: discriminating regression suite for the audit fixes (metrics cardinality, breaker half-open release, contradiction-scan dedupe, future-version belief semantics, snapshot cleanup, Graph redirects, retention NULL handling, erasure snapshot purge, Redis fail-open, and more).

### Changed (breaking-ish contract tightenings)
- **Error mapping sanitized and reclassified:** ingestion conflicts now return `409` (retryable), database-backed ingestion failures return a sanitized `503`, and client-caused ingestion failures return `400` with a fixed detail (previously every `IngestionError` was a `400` echoing the wrapped exception text, including SQL/bind parameters). Diff/supersedes failures likewise return fixed details. Wrong admin confirmation tokens now return `400` instead of `500`.
- **Input bounds:** search query / ask question capped at 4000 chars, `reviewed_by` at 255, document list pagination bounded (`limit ≤ 1000`), and `list_versions` gained bounded pagination with default limit 1000 (previously unbounded).
- **Config fail-fast:** numeric settings are now range-validated at startup (`embedding_dim > 0`, `retrieval_top_k ≥ 1`, scores/alphas/thresholds in `[0, 1]`, token/temperature bounds); previously accepted out-of-range values now fail startup loudly instead of producing runtime 500s or nonsense scores.
- **NLI backend selection fails fast:** an unknown `nli_backend` string now raises `ValueError` instead of silently loading the heavy transformers model.
- **CLI:** `ask` exits non-zero on degraded internal-error responses; SharePoint sync maps Graph/ingestion failures to a clean exit 1; several `--help` summaries rewritten for accuracy.
- Internal: ORM relationships use default `lazy="select"` (explicit `selectinload` where needed); contradiction cache keys are directional (reversed pairs no longer inherit transposed directional scores).

### Fixed
- **Bitemporal correctness:** future-scheduled ingests no longer destroy the currently-valid version's belief (and retrieval no longer double-returns predecessor+successor after the future date — `eff_valid_to` successor-cap); effective successors correctly cap preset `valid_to` rows; equal-`valid_from` predecessors are belief-closed instead of violating the exclusion constraint on every retry.
- **Hybrid retrieval crash:** a BM25-matching chunk with `embedding=NULL` produced a NULL blended score that crashed the whole search; scores are now coalesced and NULLs sort last (plus a defensive Python skip).
- **Retention data-loss risk:** `retention_candidates` used `MAX(valid_to)`, which ignores NULLs — a document with an expired version plus a live open-ended version could be proposed for deletion. Now requires every version closed (`HAVING COUNT(valid_to) = COUNT(id)`).
- **Erasure completeness:** tenant/document/retention erasure now also purges the erased versions' raw snapshot files from disk (previously DB rows only).
- **Contradiction scan:** duplicate pairs no longer mis-assign positional NLI batch results to later pairs; `unavailable` results are no longer cached (service or NLI layer), so a recovered backend is actually retried; numeric-conflict rule abstains on unknown similarity instead of firing on any differing numbers.
- **Circuit breaker:** half-open trials are released on non-retryable responses and cancellation (previously wedged open forever), and stale closed-state callers can no longer corrupt/release a newer trial's state.
- **Ingest robustness:** `ingest_folder` isolates each file in a savepoint (one bad file no longer poisons the batch session); snapshot files are cleaned up on failure/cancellation (stat-guarded, never deleting a concurrent winner's file); pre-heading preamble text is preserved instead of silently dropped; section provenance is stamped at section start; whitespace-only chunks are no longer emitted.
- **Rate limiting:** Redis failures fail open with loud logging and bounded socket timeouts instead of unhandled 500s on every request; `_ready_` exempt alongside `/` and `/health`.
- **HTTP/routing races:** document creation and SharePoint sync-state creation use savepoints and map unique-constraint races to `409`/re-select instead of `500`; failed SharePoint syncs now write an audit row and return a sanitized `503`.
- **Classify/summarize:** NFC normalization (NFD≡NFC text no longer forces a meaning change); summary grounding uses token-set equality (a hallucinated `"2"` no longer passes via `"22"`).
- **Metrics:** unmatched paths and non-standard methods use bounded labels (`"unmatched"`/`"OTHER"`) instead of unbounded cardinality growth.
- **Ops paths:** export temp files are cleaned up on any failure including cancellation and the pooled connection is released before streaming; lifespan disposes the DB engine even when startup checks fail; Graph downloads stream with a running size cap and follow pre-signed redirects with `Authorization` stripped cross-origin.

### Performance
- Candidate generation: pre-normalized NumPy scoring (measured ~50× at 500 chunks vs the previous Python loop).
- Diff path: classification/summarization run with bounded concurrency and alignment off the event loop (previously fully sequential per section).
- Section alignment at production dimension (1024) uses BLAS matmul + precomputed token sets (200×200 measured 3.18s → ~0.3s including first-call imports).
- Ingest: parse/hash/chunk/snapshot run in worker threads; embeddings use bounded concurrency; the source file is hashed once instead of being read three times.
- Supersedes detection: one texts-only preload query per document with cached word sets (was per-pair refetches).
- SharePoint sync state: row/result caching instead of per-item re-SELECTs and whole-JSONB-map copies.
- Transformers NLI: process-wide cached factory (no model reload per request), single-flight lazy load, inference off the event loop; Ollama `predict_batch` concurrency capped at 8.
- `classify_change` computes each hash/signature scan once (~2× on its regex portion).

### Documentation
- Senior-level documentation overhaul across `src/` (module design notes, invariants, Google-style Args/Returns/Raises, stale-claim corrections) with zero behavior changes; repository is `ruff format`-clean (132 files) and keeps the 100% docstring-coverage (interrogate) and pydoclint gates.
- Unit suite: 950 tests passing locally (7 skipped), up from 918 at the start of the audit cycle.

## [0.2.0] — 2026-12-06

**NOT production ready.** Data/silver/evaluation pipeline, operations hardening and observability on top of 0.1.4. **B8 / Phase 4 remains HUMAN-BLOCKED: 0/40 `human_verified`.** Nothing here is human-verified; silver is LLM-annotated. Details: `docs/hardening/REPORT.md`, `docs/data/DATASHEET.md`, `docs/eval/RESULTS.md`, `docs/limitations.yaml`.

### Added — Data acquisition & real PT-PT corpus (DA0–DA6)
- `scripts/data/`: polite HTTP client (identifying UA, rate limit, `Retry-After`, backoff+jitter, ETag cache), manifest schema+validator (9 required provenance fields), PII scanner (email/phone/**NIF checksum**/IBAN), seeded document selection, Wikipedia-dump fetcher, independent `difflib` change miner, constructed temporal QA, human annotation CLI.
- Real corpus: **14 documents / 90 versions** from PT Wikipedia dumps (CC BY-SA), 1 excluded for PII, ingested through the normal `IngestionPipeline` into tenant `benchmark`; `make data-fetch` verifies hashes (drift → error).
- 160 stratified `auto_proposed` contradiction candidates; 150 `constructed` temporal questions with mechanically verified answer spans.
- Legal pre-flight (`docs/data/SOURCES.md`): EUR-Lex, DRE, ASSIN/ASSIN 2, PORTULAN **not used** pending verifiable licences (`docs/QUESTIONS.md` Q13–Q17).

### Added — Silver-standard LLM annotation (LS1–LS6) — NOT B8
- `scripts/eval/silver/`: annotator ensemble (2 prompt configurations × 3 self-consistency samples, JSON `format`, `seed`, evidence-substring check, bounded retries), strict aggregation, known-truth SYNTHETIC-CONTROLs with a **pre-committed 0.75 gate**, content-addressed cache + hard call budget, silver evaluation (bootstrap CIs, coverage, `calibrated=proxy`), PT-PT question review, blind 40-item human-validation sample.
- Real run with `qwen2.5:7b`: **54 `llm_silver` / 106 `needs_human`** of 160; controls passed. **0 silver contradictions** → contradiction recall not measurable. Annotators are **not model-independent**.

### Added — Operations, security & observability
- `GET /ready` (503 when DB unavailable) and `GET /metrics` (dependency-free Prometheus registry, gated by `PALIMPSESTO_METRICS_ENABLED`); structured JSON logging (`PALIMPSESTO_LOG_FORMAT`); OpenTelemetry tracing (API-only, optional `[otel]` extra); Prometheus alert rules + Grafana dashboard (`deploy/observability/`).
- Ollama retries with jitter + `Retry-After`; Redis-capable shared rate-limit store (optional `[ratelimit]` extra).
- Container hardening: digest-pinned base, apt upgrade, pip/dev tooling removed from runtime; **trivy scan + SPDX SBOM** in CI; pattern-based secret scan in CI.
- `alembic check` in CI; migration **`005_timestamps_not_null`**; `signals` JSONB on PostgreSQL.

### Fixed
- **retrieval:** asyncpg `:param::vector` bind (hybrid/vector search raised a syntax error); explicit `0` knobs silently replaced by defaults.
- **api:** route-raised 404s converted to 500s by a generic handler (`/diff`, `/supersedes`); `/ask` returned internal exception text to clients.
- **contradictions:** NLI cache key ignored mode/threshold/similarity; mixed-embedding section alignment never paired sections; idle rate-limit keys leaked.
- **docker:** runtime image missing `scripts/`/`deploy/`; pip/setuptools CVEs.

### Changed
- Coverage gate **65 → 75** (measured **89%** unit, 636 tests); README/CHANGELOG/datasheet/RESULTS/limitations updated.
- B8 gate code unchanged; `make eval-contradictions` still refuses to certify B8 below 40 human-verified pairs.

## [0.1.4] — 2026-12-04

**NOT production ready.** Security hardening + full documentation; human-owned items pending (`docs/hardening/REPORT.md`, `docs/LIMITATIONS.md`, `docs/hardening/FINDINGS.md`, `docs/QUESTIONS.md`). No invented results.

### Added — WP1 authentication, authorization & multi-tenant (`hardening/wp1-auth-tenancy`, PR #5)
- `PALIMPSESTO_AUTH_MODE=none|api_key|oidc` (legacy `require_auth`→`api_key`); production fail-fast `fail_fast_if_insecure_production`; `PALIMPSESTO_*`.
- OIDC/JWT `Principal`, JWKS (`pyjwt[crypto]>=2.13.0`, TTL + kid refresh + serve-stale, iss/aud/exp/nbf, allow-list, `alg=none` never, tenant claim, `nli...`); 401 generic; secret-free logs.
- RBAC `ENDPOINT_ROLES` 16 ops `admin>editor>reader`, `enforce_endpoint_role` fail-closed 403-before-422; `PATCH /contradictions/{id}`=editor, `DELETE`=admin (not `POST /review`).
- Tenant isolation 3 layers; migrations `003_tenant_id`, `004_rls`; **RLS fail-closed** `tenant_id::text=NULLIF(current_setting('app.tenant_id',true),'')` + `OR pg_has_role('rls_bypass')` + `EXISTS` + `FORCE`; `app.tenant_id` transaction-LOCAL `set_config`; `set_rls_bypass`; `verify_rls_binding` + `PALIMPSESTO_REQUIRE_RLS`.
- Roles `migrator`/`app`/`rls_bypass` (non-superuser, `NOBYPASSRLS`); `docker-init.sql`; `docker-compose.production.yml`; `PALIMPSESTO_REQUIRE_RLS=true` production; Alembic as `migrator`.
- Cross-tenant tests parametrized per OpenAPI route; role×endpoint; token (`alg=none`/`aud`/`exp`); secret-free; `mypy --strict`; bandit `-ll`.
- Python `>=3.12,<3.14` (CI 3.12+3.13; Docker 3.12; `fastapi==0.165.0`+`opentelemetry-api==1.45.3`); `make test -m not integration`; `palimpsesto health` `SELECT 1` non-swallowed; `test_ingest_command` root-cause; **bandit B110 removed**; `pip-audit --skip-editable`.
- pre-existing `palipsesto`→`palimpsesto` (docker/CI); `check_docs_only` CI; (`hardening/wp1-auth-tenancy` fixups 1-5).

### Added — WP2 security perimeter (`hardening/wp2-security-perimeter`, PR #6)
- **CORS allowlist**: `PALIMPSESTO_CORS_ORIGINS`, production forbids `*`, credentials only without `*`. 
- **Rate limiting**: `PALIMPSESTO_RATE_LIMIT_*`, `RateLimitMiddleware`, in-memory sliding-window per IP, general + stricter unauthenticated tier, `429`+`Retry-After`, `/`+`/health` exempt, default off / production on. 
- **`pip-audit --skip-editable`**; `make audit`.

### Added — WP-docs full documentation (`docs/codebase-documentation`, PR #9)
- **Documentation-only** (AST-equivalence proof `scripts/check_docs_only.py`); docstrings **interrogate 100%**, ruff pydocstyle D google, **pydoclint**, English code / **PT-PT docs**; `mkdocs` strict + material + mermaid + mkdocstrings; `docs/` site; generated `reference/configuration.md`, `docs/openapi.json`, `docs/MODULE_MAP.md`; **verified mermaid 13/13** (`mkdocs-material==9.8.2`, `mkdocstrings==1.0.8`, `mkdocstrings-python==2.0.11`, `pymdown-extensions==13.1.2`); `docs-check`; CI `docs`; `docs` extra; `CONTRIBUTING`; `docs/LIMITATIONS`; `docs/hardening/REPORT`, `BASELINE`, **`FINDINGS`**, `docs/QUESTIONS`; `docs/adr/0001`; `docs/GLOSSARY`; **`benchmark/` documented**; `docs/CHANGELOG`.
- `docs/hardening/FINDINGS`: note `PATCH` vs `POST /review`; `revogada` never produced; `nli_score` uncalibrated; etc. **Nothing invented.**

### Fixed (pre-existing)
- asyncpg cross-event-loop pool poisoning (`test_ingest_command`, `test_cli` ordering; `tests/conftest` disposal).
- **`test_default_settings`** env isolation; `test_ingest...`; `docs/index.html` conflict (excluded); `nli_transformers` B110; silent CLI `SELECT 1`; `app.tenant_id` `''`/`NULLIF`; `SET ROLE` pooled; `alembic` audit micro-txn commit; `_is_sqlite_url` order.

## [0.1.3] — 2026-12-04

### Fixes
- **fix(retrieval): `_bm25_search` ligava `:version_ids`** — regressão da v0.1.1 (`4d82ac6`); todo o BM25 falhava com `InvalidRequestError` e `search`/`ask` degradavam para `no_evidence`. **v0.1.1 e v0.1.2 afectadas.** Regressão unitária + teste de integração com SQL real.

### CI / Release
- **CI:** serviço Postgres `pgvector/pg16` + `alembic upgrade head` (testes de integração correm no CI; antes saltavam sempre); unit/integração em runs separados (evita `Future attached to a different loop`); gate de cobertura `--cov-fail-under=65`; `ruff` cobre `benchmark/`.
- **Release:** workflow novo em tags `v*` — lint/mypy/testes → build sdist+wheel → `twine check` → PyPI *trusted publishing* (OIDC).

### Changed
- **Versão com fonte única:** `[tool.hatch.version] path` → `__init__.__version__` (agora `0.1.3`); API/`/health`/`/` usam `__version__` (os releases v0.1.0–v0.1.2 reportavam sempre `0.1.0`).
- **Testes:** 3 testes CLI `skipif(True)` → guarda real de BD (**302 passed / 0 skipped** com BD).
- **Docs:** `known_at` honesto (CHANGELOG/docs; README já estava correcto); `PRODUCTION_READINESS` reflecte API-key auth + validação de config + Dockerfile + bandit gated; README nota de auth desde v0.1.2; `[project.urls]`.

## [0.1.2] — 2026-12-02

Hardening de produção. **Não production-grade.**

- **Auth opcional por API-key** (`PALIMPSESTO_REQUIRE_AUTH`, default off; `Authorization: Bearer`/`X-API-Key`) + **validação de config de produção fail-fast** (CORS `*`, password de dev, `require_auth` sem key).
- **`local_files_only`** para cache HF offline; **`Dockerfile` non-root + multi-stage + healthcheck**.
- CI Docker: `tests/` não ignorado (`.dockerignore`).

## [0.1.1] — 2026-12-02

Auditoria de segurança e produção. **Não production-grade.**

- **Segurança:** path traversal CRITICAL (`file_path` allowed-root); injeção tsquery HIGH (sanitize); bandit `B101`/`B615` → `raise`; **`B608` → `= ANY(:version_ids)`** (bind array; *introduziu a regressão BM25 corrigida em [Unreleased])*.
- **Hardening:** caches NLI limitados (FIFO 4096); `PALIMPSESTO_CORS_ORIGINS` + guard de `allow_credentials`; `confidence_threshold=0` honrado; auto-`valid_to` + `supersedes_id`; docs off em produção; `.dockerignore`; `PRODUCTION_READINESS.md`.
- **Docs/CI:** README reestruturado; Pages sem workflow conflituoso; `pip-audit` no CI; `tests/` no image; greenlet/aiosqlite; mypy `[nli]`.

## [0.1.0] — 2026-12-02

First public release. **Não production-grade. Não inventa dados de avaliação.**

### Fase 1 — MVP
- Ingestão versionada: hash SHA-256 + snapshot; `valid_from`/`valid_to`; `ingested_at` (transaction time; **`known_at` NÃO implementado em v0.1.0**); `version_no`; **embeddings por chunk** (graceful); pgvector; Alembic `001`.
- Parsing PDF (`pdfplumber`), DOCX, Markdown, texto. Chunking `section`/`fixed` + **guarda infinito** + overlap clamp.
- Pesquisa temporal híbrida **BM25 + pgvector cosine** + `as_of`; fallback posicional/BM25; `or→if None`.
- `POST /ask` fontes + recusa `no_evidence` + `confidence` + `warnings`; LLM Ollama temp0; prompt-injection-safe.
- API FastAPI + CLI Typer; `GET /documents`,`/search`,`/diff`,`/contradictions`,`/supersedes/suggestions`,`/health`.
- `docker compose` (db pgvector + Ollama + api); `Dockerfile`; `Makefile`. **Secção 5** verificada.

### Fase 2 / 2.5 — Diff semântico
- `align_sections` reconstrução + cosine + `scipy.linear_sum_assignment` + limiar + **1↔1**; `alignment_mode`; metadados excluídos.
- `ChangeType` (PT); sha256 `inalterada`; regex números/datas/negação + números-em-palavra + `úteis↔corridos`; **NLI bidirecional**; `nli_available`.
- `summarize_change` Ollama temp0 PT-PT JSON; **`verify_summary_grounded`**; fallback excertos.
- **`NLIClassifier`** + `nli_status=unavailable` (nunca `neutral` silencioso); `OllamaNLI` + `TransformersNLIClassifier` **`MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`** CPU eval + seeds; `[nli]`; cache + batch.
- `nli_score`,`nli_score_ab/ba`,`nli_available`,`nli_status`,`similarity`,`alignment_mode`,`is_metadata`; CLI `--verbose`.
- `eval_diff` + `diff_gold.yaml`; `eval_nli_backends`; `N/A`. (Corrigido `temperature or→0.0`, `Enum`, `tsvector`, `or→None`.)

### Fase 3 — Contradições (B1–B7; **B8 bloqueado por dados**)
- `find_candidates` as_of vigente cross-doc top-k + `max_pairs`.
- `detection_mode nli_only/rules_only/hybrid`; simétrico; numérico; hard negative `férias↔baixa`; **NLI indisponível=erro, nunca 0**.
- `predict_batch`; cache `(sha256,sha256,model)`; `n_pairs_evaluated/cached`,`time_total_ms`.
- **Estados §7** `candidata→descartada|pendente→confirmada|rejeitada→resolvida`, inválido→erro, `confirmada→pendente`; `resolvida`.
- `GET /contradictions?status=&as_of=`, `PATCH`, CLI `list --status --verbose`, `/ask warnings`.
- **Schema aditivo** `002_contradictions_phase3`. `eval_contradictions` pronto; **synthetic smoke separado não-B8**; `contradiction-draft`.
- **B8 hard-stop `contradiction_gold.yaml`≥40.**

### Fase 4 — Avaliação (pipeline; **bloqueado por dados**)
- `run_eval.py` B0–B3, recall@k, temporal_precision, correct_refusal, latency, accuracy não fabricada, 3 seeds + bootstrap 95%, `eval_runs`.
- `make eval`, `make benchmark-draft`, `annotation_guidelines.md`, `docs/report.md`, `docs/limitations.md`. `make test/lint/test-integration`, `make eval-*`. `docs/index.html` + Pages.

### Qualidade
- **295+ testes**; **mypy strict**; **ruff**; `@pytest.mark.integration`; CI + Pages. **mypy/ruff limpos.**

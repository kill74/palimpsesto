# Module map (generated)

> Gerado por `scripts/gen_module_map.py`. Não editar à mão. `cov` = docstrings `(covered/total)`; `pub` = símbolos públicos.

| ficheiro | propósito | pub | cov | estado |
|---|---|---|---|---|
| `src/palimpsesto/__init__.py` | Palimpsesto - knowledge base with temporal memory for versioned documents. | 0 | 1/1 | — |
| `src/palimpsesto/api/__init__.py` | HTTP API package. | 0 | 1/1 | — |
| `src/palimpsesto/api/auth.py` | Authentication (none \| api_key \| oidc), principal model, and prod checks. | 13 | 24/24 | — |
| `src/palimpsesto/api/main.py` | FastAPI application assembly for Palimpsesto. | 5 | 7/7 | — |
| `src/palimpsesto/api/metrics.py` | Minimal Prometheus-text metrics (no external dependency). | 5 | 11/11 | — |
| `src/palimpsesto/api/ratelimit.py` | Per-client sliding-window rate limiting (two tiers, 429 on excess). | 18 | 31/31 | — |
| `src/palimpsesto/api/rbac.py` | Endpoint authorization: central registry of minimum roles, fail-closed. | 2 | 3/3 | — |
| `src/palimpsesto/api/routes/__init__.py` | Route aggregator for the REST API. | 0 | 1/1 | — |
| `src/palimpsesto/api/routes/admin_data.py` | Admin-only data-lifecycle routes: export, erase, retention (admin role). | 6 | 9/9 | — |
| `src/palimpsesto/api/routes/admin_sharepoint.py` | Admin-only SharePoint delta-sync trigger (admin role, audited, idempotent). | 2 | 4/4 | — |
| `src/palimpsesto/api/routes/ask.py` | Question answering with grounded sources (``POST /ask``, reader role). | 1 | 3/3 | — |
| `src/palimpsesto/api/routes/contradictions.py` | Contradiction review queue: list/read (reader), transition (editor), delete (admin). | 4 | 5/5 | — |
| `src/palimpsesto/api/routes/diff.py` | Version-to-version diff endpoint (``GET``/``POST /diff``, reader role). | 2 | 5/5 | — |
| `src/palimpsesto/api/routes/documents.py` | Document and version CRUD plus ingestion (editor/admin by RBAC). | 10 | 18/18 | — |
| `src/palimpsesto/api/routes/evidence.py` | Evidence pack endpoint (``POST /evidence``, reader role). | 2 | 3/3 | — |
| `src/palimpsesto/api/routes/search.py` | Temporal hybrid search endpoint (``GET /search``, reader role). | 1 | 2/2 | — |
| `src/palimpsesto/api/routes/supersedes.py` | Supersedes *suggestions* endpoint (``GET /supersedes/suggestions``, reader). | 1 | 5/5 | — |
| `src/palimpsesto/api/routes/timeline.py` | Document timeline endpoint (``GET /documents/{id}/timeline``, reader). | 1 | 2/2 | — |
| `src/palimpsesto/api/routes/ui.py` | Static single-page web interface (``GET /ui``, unauthenticated shell). | 1 | 2/2 | — |
| `src/palimpsesto/api/schemas.py` | Pydantic request/response schemas for the HTTP API boundary. | 25 | 36/36 | — |
| `src/palimpsesto/cli/__init__.py` | CLI package: re-exports the Typer `app` from `palimpsesto.cli.main`. | 0 | 1/1 | — |
| `src/palimpsesto/cli/main.py` | Main CLI entry point for Palimpsesto (`palimpsesto` Typer app). | 20 | 42/42 | — |
| `src/palimpsesto/config.py` | Application configuration (pydantic-settings), validated fail-fast. | 4 | 16/16 | — |
| `src/palimpsesto/connectors/__init__.py` | Document source connectors: currently SharePoint via Microsoft Graph only. | 0 | 1/1 | — |
| `src/palimpsesto/connectors/graph.py` | Microsoft Graph client with an SSRF allow-list and polite retries. | 7 | 12/12 | — |
| `src/palimpsesto/connectors/sharepoint.py` | SharePoint source via Microsoft Graph delta sync and version history. | 31 | 39/39 | — |
| `src/palimpsesto/contradictions/__init__.py` | Contradictions package (Phase 3): candidates -> detection -> lifecycle. | 0 | 1/1 | — |
| `src/palimpsesto/contradictions/candidates.py` | Contradiction candidate generation (PALIMPSESTO.md §6 F6, phase 3). | 4 | 8/8 | — |
| `src/palimpsesto/contradictions/detection.py` | Contradiction detection with three configurable modes (RQ2 ablation). | 4 | 8/8 | — |
| `src/palimpsesto/contradictions/service.py` | Phase-3 contradiction service: scan candidates -> detect -> persist. | 4 | 11/11 | — |
| `src/palimpsesto/contradictions/states.py` | Contradiction lifecycle state machine (PALIMPSESTO.md §7). | 5 | 6/6 | — |
| `src/palimpsesto/data_lifecycle.py` | Tenant-scoped data lifecycle: export, erasure, retention and audit log. | 8 | 20/20 | — |
| `src/palimpsesto/db/__init__.py` | Database package: ORM models and the tenant-scoped session factory. | 0 | 1/1 | — |
| `src/palimpsesto/db/models.py` | SQLAlchemy 2.0 ORM models: documents, versions, chunks, contradictions. | 11 | 19/19 | — |
| `src/palimpsesto/db/session.py` | Database connection and session management with tenant scoping (WP1). | 11 | 23/23 | — |
| `src/palimpsesto/ingest/__init__.py` | Public ingestion facade: parsing, chunking, hashing, snapshots, pipeline. | 0 | 1/1 | — |
| `src/palimpsesto/ingest/chunking.py` | Split parsed documents into indexable chunks, preserving provenance. | 5 | 8/8 | — |
| `src/palimpsesto/ingest/hash.py` | Content hashing for document versioning and deduplication. | 3 | 4/4 | — |
| `src/palimpsesto/ingest/ocr.py` | Opt-in OCR for scanned pages (requires the ``[ocr]`` extra). | 9 | 11/11 | — |
| `src/palimpsesto/ingest/parsing.py` | Parse supported files (PDF, DOCX, Markdown, HTML, TXT) into text plus sections. | 10 | 25/25 | — |
| `src/palimpsesto/ingest/pipeline.py` | Ingestion pipeline: one source file in, one versioned, embedded DB version out. | 8 | 24/24 | — |
| `src/palimpsesto/ingest/sharepoint_sync.py` | Drive one SharePoint delta sync into the normal ingestion pipeline. | 4 | 5/5 | — |
| `src/palimpsesto/ingest/snapshot.py` | On-disk raw-file snapshots, one per ingested document version. | 7 | 12/12 | — |
| `src/palimpsesto/ingest/states.py` | Version-status lifecycle transitions (PALIMPSESTO.md §6). | 4 | 5/5 | — |
| `src/palimpsesto/ingest/watch.py` | Poll a folder and ingest documents once they have stopped changing. | 2 | 4/4 | — |
| `src/palimpsesto/llm/__init__.py` | LLM and NLI entry points. | 0 | 1/1 | — |
| `src/palimpsesto/llm/client.py` | Async Ollama client with retry/backoff and a per-origin circuit breaker. | 11 | 22/22 | — |
| `src/palimpsesto/llm/nli.py` | NLI (natural language inference) classifier abstraction. | 17 | 25/25 | — |
| `src/palimpsesto/llm/nli_transformers.py` | Dedicated multilingual NLI backend via HuggingFace transformers. | 3 | 11/11 | — |
| `src/palimpsesto/log_config.py` | Logging configuration (text or structured JSON). | 3 | 6/6 | — |
| `src/palimpsesto/notifications.py` | Best-effort outbound webhook notifications (pilot alerting). | 1 | 4/4 | — |
| `src/palimpsesto/observability.py` | OpenTelemetry tracing (API-only instrumentation; SDK optional). | 4 | 8/8 | — |
| `src/palimpsesto/retrieval/__init__.py` | Temporal retrieval entry points. | 0 | 1/1 | — |
| `src/palimpsesto/retrieval/temporal.py` | Temporal retrieval engine with hybrid search (BM25 + vectors). | 6 | 19/19 | — |
| `src/palimpsesto/temporal/__init__.py` | Temporal package: version diffing and supersedes detection. | 0 | 1/1 | — |
| `src/palimpsesto/temporal/align.py` | Section alignment between two document versions. | 10 | 20/20 | — |
| `src/palimpsesto/temporal/analyzer.py` | Temporal operations: version diff and supersedes candidate detection. | 7 | 19/19 | — |
| `src/palimpsesto/temporal/classify.py` | Classification of section changes between document versions. | 11 | 20/20 | — |
| `src/palimpsesto/temporal/summarize.py` | Semantic summary for `alterada_no_significado` changes, with grounding. | 3 | 5/5 | — |
| `src/palimpsesto/ui/__init__.py` | Static web interface assets for Palimpsesto (served by the UI router). | 0 | 1/1 | — |
| `tests/__init__.py` | Tests package. | 0 | 1/1 | — |
| `tests/conftest.py` | Test configuration and fixtures. | 7 | 9/9 | — |
| `tests/test_admin_data.py` | Admin data-lifecycle API routes and CLI (lifecycle logic is integration-tested). | 9 | 3/25 | — |
| `tests/test_admin_sharepoint.py` | Admin SharePoint sync route (thin wrapper; sync logic tested separately). | 3 | 7/23 | — |
| `tests/test_adversarial_phase2x.py` | Fase 2.x adversarial cases (no Ollama; deterministic + conservative). | 6 | 7/9 | — |
| `tests/test_align.py` | Fase 2 tests: section alignment. | 41 | 3/49 | — |
| `tests/test_annotate.py` | Tests for the human annotation CLI (DA5). State machine only; no human data. | 9 | 10/10 | — |
| `tests/test_api.py` | Tests for API endpoints. | 42 | 31/81 | — |
| `tests/test_ask_route.py` | Unit tests for the /ask route with fake retriever/LLM/DB (no network). | 9 | 3/39 | — |
| `tests/test_audit_regressions.py` | Regression tests for the senior audit fixes (leaks/bugs/perf/security). | 26 | 27/45 | — |
| `tests/test_auth_oidc.py` | WP1: OIDC/JWT authentication + principal model unit tests. | 54 | 14/65 | — |
| `tests/test_authz_matrix.py` | WP1-C6: auth matrix parametrized over the OpenAPI route list. | 17 | 6/21 | — |
| `tests/test_backup_restore.py` | Unit tests for backup/restore helpers (no database). | 4 | 1/5 | — |
| `tests/test_branch_edges.py` | Targeted branch tests to close partial-branch gaps. | 12 | 1/18 | — |
| `tests/test_candidates.py` | Unit tests for candidate generation/scoring (no real DB). | 6 | 3/18 | — |
| `tests/test_check_secrets.py` | Tests for the pattern-based secret scanner (synthetic fixtures). | 2 | 1/3 | — |
| `tests/test_chunking.py` | Tests for text chunking. | 22 | 23/23 | — |
| `tests/test_classify.py` | Fase 2 tests: change classification. | 81 | 9/83 | — |
| `tests/test_cli.py` | Tests for CLI commands. | 19 | 21/24 | — |
| `tests/test_cli_commands.py` | Tests for CLI command bodies and display paths (fake DB/endpoints). | 30 | 1/81 | — |
| `tests/test_cli_documents.py` | Tests for the `documents` CLI sub-typer (list/show/timeline). | 7 | 3/26 | — |
| `tests/test_concurrency.py` | Concurrency regression: parallel ingests of one document stay consistent. | 2 | 2/5 | — |
| `tests/test_config.py` | Tests for configuration. | 36 | 29/40 | — |
| `tests/test_constructed_questions.py` | Tests for the constructed QA pipeline (DA3). Synthetic fixtures only. | 5 | 4/7 | — |
| `tests/test_contradiction_service_unit.py` | Unit tests for ContradictionService.scan (no DB, no NLI model). | 11 | 5/33 | — |
| `tests/test_cors.py` | WP2.1 CORS allowlist: production forbids `*` origins; default retrocompatível. | 4 | 1/5 | — |
| `tests/test_cov_api.py` | Targeted coverage tests for API route/schema error and edge branches. | 35 | 1/128 | — |
| `tests/test_cov_cli.py` | Coverage-targeted tests for CLI, retrieval, temporal and observability edges. | 53 | 20/131 | — |
| `tests/test_cov_db.py` | Coverage-targeted tests for db/session, db/models, data_lifecycle, config. | 45 | 12/75 | — |
| `tests/test_cov_ingest.py` | Coverage tests for ingest pipeline / snapshot / SharePoint sync error paths. | 117 | 5/164 | — |
| `tests/test_cov_llm.py` | Coverage tests for Graph, SharePoint, LLM client and NLI backends. | 69 | 3/150 | — |
| `tests/test_cov_parsing.py` | Coverage tests for ingest parsing/OCR/chunking branches missed elsewhere. | 98 | 5/151 | — |
| `tests/test_data_fetch.py` | Tests for the data-acquisition layer (DA0/DA1). No live network in CI. | 14 | 15/17 | — |
| `tests/test_data_lifecycle.py` | Data lifecycle (export/erase/retention/audit) tests. | 8 | 4/10 | — |
| `tests/test_data_lifecycle_unit.py` | Unit tests for data lifecycle control flow with a fake session. | 11 | 1/25 | — |
| `tests/test_diff_by_date.py` | Date-based diff resolution (``as_of_a``/``as_of_b`` on ``/diff``). | 29 | 5/54 | — |
| `tests/test_diff_integration.py` | Fase 2 integration test (marked; skipped if no DB/Ollama). | 2 | 3/3 | — |
| `tests/test_e2e_api_integration.py` | End-to-end integration: ingest férias v1->v3, GET /diff via API (real DB + Ollama). | 1 | 2/4 | — |
| `tests/test_edge_branches.py` | Targeted branch/edge tests for modules with partial branches. | 15 | 1/17 | — |
| `tests/test_embedding_pooling.py` | Embedding waits must not pin pooled DB connections (routes/search+ask). | 5 | 5/19 | — |
| `tests/test_eval_contradictions.py` | Tests for eval_contradictions (tooling, synthetic; no real gold; B8 still blocked). | 8 | 2/10 | — |
| `tests/test_eval_runs_tenant.py` | EvalRun tenant scoping (migration 013): model defaults, isolation, DDL. | 17 | 5/21 | — |
| `tests/test_evidence_pack.py` | Tests for POST /evidence (direct route calls) and the offline verifier. | 21 | 1/46 | — |
| `tests/test_external_nli.py` | Tests for external NLI proxy evaluation (DA4). Synthetic stand-in only. | 5 | 6/7 | — |
| `tests/test_forbidden_wording.py` | Forbidden-wording guard (LS8.4). | 1 | 2/2 | — |
| `tests/test_hash.py` | Tests for content hashing. | 17 | 18/18 | — |
| `tests/test_known_as_of_reads.py` | `known_as_of` on temporal reads: diff, contradictions list, supersedes. | 40 | 4/56 | — |
| `tests/test_known_time.py` | Bitemporal knowledge-time tests (ADR 0002). Integration: real Postgres. | 6 | 8/11 | — |
| `tests/test_llm.py` | Tests for LLM client. | 32 | 24/35 | — |
| `tests/test_log_config.py` | Tests for structured logging configuration. | 4 | 2/6 | — |
| `tests/test_metrics.py` | Tests for the minimal Prometheus-text metrics registry. | 5 | 2/8 | — |
| `tests/test_miner.py` | Tests for the independent change miner (DA2). Synthetic fixtures only. | 6 | 7/8 | — |
| `tests/test_models.py` | Tests for database models. | 23 | 24/24 | — |
| `tests/test_mutation_score.py` | Tests for the mutation-score ratchet (real counts, never estimated). | 4 | 1/6 | — |
| `tests/test_nli.py` | Fase 2 tests: NLI classifier (no Ollama needed). | 25 | 1/26 | — |
| `tests/test_nli_ollama_unit.py` | Unit tests for the Ollama NLI backend and JSON parsing (no network). | 4 | 1/8 | — |
| `tests/test_nli_transformers.py` | Tests for the transformers NLI backend without downloading models. | 5 | 6/28 | — |
| `tests/test_notifications.py` | Tests for best-effort webhook notifications (no real network; respx). | 9 | 11/11 | — |
| `tests/test_notifications_lifecycle.py` | Lifecycle webhooks + audit for version revoke/reactivate (pipeline). | 10 | 7/20 | — |
| `tests/test_observability.py` | Tests for tracing configuration and the observability assets. | 7 | 8/9 | — |
| `tests/test_ocr.py` | OCR module tests with a fake engine (real OCR needs external binaries). | 11 | 3/27 | — |
| `tests/test_parsing.py` | Tests for document parsing. | 21 | 22/22 | — |
| `tests/test_parsing_formats.py` | Coverage tests for PDF/DOCX parsing (real file formats, no network). | 6 | 4/8 | — |
| `tests/test_parsing_html.py` | Tests for the HTML parser (stdlib ``html.parser``, headings as sections). | 19 | 2/21 | — |
| `tests/test_phase3_contradictions.py` | Phase 3 contradiction tests (no real Ollama; synthetic pairs marked synthetic). | 35 | 3/39 | — |
| `tests/test_pipeline.py` | Tests for ingestion pipeline. | 25 | 41/41 | — |
| `tests/test_properties.py` | Property-based tests (hypothesis) for parsers, sanitizers and helpers. | 8 | 4/11 | — |
| `tests/test_rate_limit.py` | WP2.2 in-memory rate limiting: sliding window, 429 + Retry-After, two tiers. | 14 | 5/24 | — |
| `tests/test_rbac.py` | WP1: RBAC registry coverage + endpoint role enforcement (fail-closed). | 20 | 7/27 | — |
| `tests/test_readiness.py` | Tests for the readiness gate runner (package 7). | 5 | 2/7 | — |
| `tests/test_retrieval.py` | Tests for retrieval engine. | 44 | 38/49 | — |
| `tests/test_rls.py` | Row-level security wiring — unit tests (no Postgres required). | 9 | 6/14 | — |
| `tests/test_rls_integration.py` | Row-level security against real Postgres — tenant isolation layer 3 (fail-closed). | 11 | 14/16 | — |
| `tests/test_routes_unit.py` | Unit tests for documents/diff/contradictions route branches (fake DB). | 38 | 4/72 | — |
| `tests/test_search_integration.py` | BM25 search against real Postgres — regression for the `:version_ids` bind. | 1 | 4/5 | — |
| `tests/test_security_audit.py` | Audit regressions: tsquery injection + path traversal. | 8 | 1/9 | — |
| `tests/test_sharepoint_graph.py` | SharePoint/Graph connector tests with mocked Graph (no live tenant). | 15 | 5/19 | — |
| `tests/test_sharepoint_sync.py` | Tests for the SharePoint -> ingest orchestration (no live tenant). | 11 | 3/16 | — |
| `tests/test_silver.py` | Tests for the LLM-silver annotation layer. No real LLM in default CI. | 25 | 3/28 | — |
| `tests/test_snapshot.py` | Tests for snapshot management. | 17 | 18/18 | — |
| `tests/test_summarize.py` | Fase 2 tests: semantic summary + grounding verification. | 19 | 1/21 | — |
| `tests/test_supersedes_route.py` | Supersedes route behaviour (DB-free, analyzer mocked). | 5 | 3/23 | — |
| `tests/test_swarm_regressions.py` | Regression tests for the 2026-12-12 swarm bug audit. | 57 | 58/82 | — |
| `tests/test_temporal.py` | Tests for temporal analyzer. | 24 | 20/25 | — |
| `tests/test_tenant_scoping.py` | WP1: tenant scoping in the session layer (data layer, not routes). | 21 | 9/27 | — |
| `tests/test_timeline.py` | Document timeline endpoint (`GET /documents/{id}/timeline`). | 4 | 2/6 | — |
| `tests/test_ui.py` | Tests for the static web interface (``GET /ui`` and ``GET /ui/``). | 5 | 2/6 | — |
| `tests/test_upload.py` | Tests for the multipart version-upload endpoint and its staging helpers. | 18 | 5/42 | — |
| `tests/test_verify_gate.py` | Tests for the human-gate verifiers (scripts/verify_gate.py). | 11 | 1/16 | — |
| `tests/test_version_revocation.py` | Tests for the operator-driven version lifecycle (revogada). | 45 | 7/75 | — |
| `tests/test_watch_folder.py` | Tests for folder watching: stability window, retries, CLI `watch` command. | 14 | 5/34 | — |
| `tests/test_wikipedia_fetch.py` | Tests for the Wikipedia dump fetcher (DA1). Synthetic XML only; no network. | 6 | 7/9 | — |
| `alembic/env.py` | Alembic environment configuration. | 3 | 4/4 | — |
| `alembic/versions/001_initial_schema.py` | Initial schema. | 2 | 3/3 | — |
| `alembic/versions/002_contradictions_phase3.py` | Phase 3 contradictions: additive nullable columns on `contradictions`. | 2 | 1/3 | — |
| `alembic/versions/003_tenant_id.py` | WP1: tenant isolation — add `tenant_id` to tenant-scoped tables. | 2 | 1/3 | — |
| `alembic/versions/004_rls.py` | WP1: row-level security — database-level tenant isolation (layer 3). | 2 | 1/3 | — |
| `alembic/versions/005_timestamps_not_null.py` | Align timestamp columns with the ORM: SET NOT NULL (backfilled). | 2 | 3/3 | — |
| `alembic/versions/006_known_time.py` | Bitemporal knowledge time: known_from/known_to + current-belief exclusion. | 2 | 3/3 | — |
| `alembic/versions/007_audit_log.py` | Data-lifecycle audit log: append-only, RLS-scoped, no content/secrets. | 2 | 3/3 | — |
| `alembic/versions/008_sharepoint_sync_state.py` | SharePoint sync state (delta token + idempotency keys), RLS-scoped. | 2 | 3/3 | — |
| `alembic/versions/009_chunk_provenance.py` | Chunk text provenance (native vs OCR) + OCR confidence/engine. | 2 | 3/3 | — |
| `alembic/versions/010_contradiction_indexes.py` | Indexes for contradiction lookups (ask warnings, list, FK cascades). | 2 | 3/3 | — |
| `alembic/versions/011_tenant_known_index.py` | Tenant+knowledge index for the retrieval belief CTE. | 2 | 3/3 | — |
| `alembic/versions/012_tenant_fk_privileges.py` | Tenant-consistency FKs, privilege tightening, uniqueness backstops. | 2 | 5/7 | — |
| `alembic/versions/013_eval_runs_tenant.py` | Tenant-scope ``eval_runs`` (benchmark runs become per-tenant). | 2 | 5/7 | — |
| `scripts/__init__.py` | Repository scripts (fetchers, validators, generators). | 0 | 1/1 | — |
| `scripts/annotation_mutants.py` | Prove which surviving mutants fall only inside type-annotation AST nodes. | 6 | 9/9 | — |
| `scripts/bench.py` | Reproducible micro-benchmarks (median + IQR, fixed seed, real environment). | 3 | 5/6 | — |
| `scripts/bench_ann.py` | ANN-vs-exact recall/latency benchmark on REAL production embeddings. | 8 | 9/11 | — |
| `scripts/bench_ratelimit.py` | Benchmark RateLimitMiddleware overhead (current implementation). | 1 | 2/8 | — |
| `scripts/check_docs_only.py` | Verify a diff changes no executable code — documentation-only proof. | 1 | 10/16 | — |
| `scripts/check_live_providers.py` | Live provider verification: Ollama, Transformers NLI, Microsoft Graph. | 1 | 5/5 | — |
| `scripts/check_secrets.py` | Pattern-based secret scan of tracked files (CI + local). | 4 | 5/6 | — |
| `scripts/data/__init__.py` | Data acquisition layer for Palimpsesto (DA0–DA4). | 0 | 1/1 | — |
| `scripts/data/annotate.py` | Human annotation CLI for contradiction candidates (DA5). | 13 | 14/15 | — |
| `scripts/data/build_candidates.py` | Build DA2 contradiction candidates from the real corpus (independent miner). | 2 | 3/3 | — |
| `scripts/data/build_corpus.py` | Fetch, select, PII-scan and normalize a real PT-PT corpus (DA1). | 4 | 6/7 | — |
| `scripts/data/build_questions.py` | Constructed temporal QA from real stored versions (DA3). | 9 | 14/15 | — |
| `scripts/data/client.py` | Polite, resumable HTTP client for data fetchers (DA1). | 4 | 8/11 | — |
| `scripts/data/eval_external_nli.py` | External NLI proxy evaluation (DA4) — EXTERNAL VALIDATION, NOT B8. | 9 | 12/13 | — |
| `scripts/data/fetchers/__init__.py` | Fetchers implementing a common interface (DA1). | 0 | 1/1 | — |
| `scripts/data/fetchers/base.py` | Common fetcher interface for versioned PT-PT sources (DA1). | 5 | 6/6 | — |
| `scripts/data/fetchers/eurlex.py` | EUR-Lex fetcher (DA1) — currently blocked by an AWS WAF challenge. | 6 | 8/8 | — |
| `scripts/data/fetchers/wikipedia_dump.py` | Wikipedia PT dump fetcher (DA1). | 5 | 9/11 | — |
| `scripts/data/ingest_corpus.py` | Ingest the fetched corpus through Palimpsesto's normal pipeline (DA1.4). | 2 | 3/3 | — |
| `scripts/data/manifest.py` | Manifest schema + validator (DA0). | 3 | 4/4 | — |
| `scripts/data/miner.py` | Independent contradiction/change miner (DA2). | 8 | 10/10 | — |
| `scripts/data/pii.py` | PII scanner for fetched PT-PT text (DA1). | 2 | 4/4 | — |
| `scripts/data/selection.py` | Seeded deterministic document selection for the benchmark corpus (DA1). | 1 | 2/2 | — |
| `scripts/eval/__init__.py` | Evaluation helpers for Palimpsesto. | 0 | 1/1 | — |
| `scripts/eval/eval_constructed.py` | Constructed temporal benchmark exploratory eval (LS4.5) — CONSTRUCTED, NOT B8. | 4 | 7/10 | — |
| `scripts/eval/silver/__init__.py` | LLM-assisted silver-standard annotation (interim, NOT B8). | 0 | 1/1 | — |
| `scripts/eval/silver/aggregate.py` | Strict / majority aggregation policy (LS2). | 3 | 5/5 | — |
| `scripts/eval/silver/annotate_sample.py` | Stratified blind sample of silver items for the minimal human step (LS6). | 2 | 3/3 | — |
| `scripts/eval/silver/annotator.py` | Annotator ensemble (LS1). | 14 | 17/19 | — |
| `scripts/eval/silver/cache.py` | Content-addressed annotation cache + call budget (LS1). | 8 | 11/12 | — |
| `scripts/eval/silver/controls.py` | SYNTHETIC-CONTROL known-truth generator (LS3). | 2 | 5/11 | — |
| `scripts/eval/silver/eval_silver.py` | Silver evaluation of the system (LS4) — SILVER, NOT B8. | 8 | 9/15 | — |
| `scripts/eval/silver/policy.py` | Pre-committed silver policy (LS2/LS3) — fixed before any real run. | 2 | 3/3 | — |
| `scripts/eval/silver/review_questions.py` | PT-PT linguistic review of constructed questions (LS5) — flags only. | 2 | 3/5 | — |
| `scripts/eval/silver/run_silver.py` | Silver run driver (LS1–LS3). Real local Ollama annotation; cached; resumable. | 2 | 7/7 | — |
| `scripts/eval/silver/schema.py` | Provenance-tier schema validator (LS8 honesty). | 3 | 4/5 | — |
| `scripts/gen_config_docs.py` | Generate `docs/reference/configuration.md` from the settings model. | 1 | 3/3 | — |
| `scripts/gen_human_todo.py` | Generate docs/HUMAN_TODO.md from gates.yaml + the recorded gate statuses. | 1 | 2/3 | — |
| `scripts/gen_module_map.py` | Generate `docs/MODULE_MAP.md`: inventory of every module + docstring coverage. | 1 | 5/6 | — |
| `scripts/gen_openapi.py` | Generate `docs/openapi.json` from the app factory (production-safe config). | 1 | 2/2 | — |
| `scripts/gen_readiness_matrix.py` | Generate READINESS_MATRIX.md from READINESS_MATRIX.yaml (single source). | 1 | 2/2 | — |
| `scripts/load_test.py` | Bounded load/soak harness for search under a slow embedding provider. | 7 | 9/15 | — |
| `scripts/mutation_score.py` | Mutation-score ratchet for a cosmic-ray session. | 2 | 3/3 | — |
| `scripts/ops/__init__.py` | Operational scripts (backup/restore drill, readiness). | 0 | 1/1 | — |
| `scripts/ops/backup_restore.py` | Backup + automated local restore drill (package 2). | 6 | 7/12 | — |
| `scripts/readiness.py` | Gate-by-gate readiness runner (package 7). | 14 | 16/17 | — |
| `scripts/verify_evidence_pack.py` | Offline verifier for evidence packs produced by ``POST /evidence``. | 2 | 6/6 | — |
| `scripts/verify_gate.py` | One-command verifiers for the human/external readiness gates. | 15 | 16/21 | — |
| `scripts/verify_sharepoint_live.py` | Live SharePoint/Microsoft Graph preflight (pilot go/no-go evidence). | 1 | 3/3 | — |
| `benchmark/__init__.py` | Benchmark harnesses (evaluation + annotation drafting; no production code). | 0 | 1/1 | — |
| `benchmark/eval_contradictions.py` | Contradiction evaluation + calibration (Phase 3, B8). | 9 | 11/14 | — |
| `benchmark/eval_diff.py` | Diff semantic evaluation (Fase 2 §13 + task). | 9 | 13/16 | — |
| `benchmark/eval_nli_backends.py` | NLI backend benchmark (Fase 2.x): transformers vs Ollama on same pairs. | 2 | 4/6 | — |
| `benchmark/make_benchmark_draft.py` | Scaffold a DRAFT benchmark question set for human annotation (Fase 4 §12). | 1 | 2/2 | — |
| `benchmark/make_contradiction_draft.py` | Generate contradiction candidates as a DRAFT for human annotation (B8). | 2 | 3/4 | — |
| `benchmark/run_eval.py` | Fase 4 evaluation pipeline (PALIMPSESTO.md §12, §13, F8). | 4 | 6/10 | — |

## Infra (não-Python)

- `Makefile` — ver ficheiro; comentários *why*; documentado em `docs/`.
- `Dockerfile` — ver ficheiro; comentários *why*; documentado em `docs/`.
- `docker-compose.yml` — ver ficheiro; comentários *why*; documentado em `docs/`.
- `docker-compose.production.yml` — ver ficheiro; comentários *why*; documentado em `docs/`.
- `docker-init.sql` — ver ficheiro; comentários *why*; documentado em `docs/`.
- `.github/workflows/ci.yml` — ver ficheiro; comentários *why*; documentado em `docs/`.
- `.github/workflows/release.yml` — ver ficheiro; comentários *why*; documentado em `docs/`.
- `.env.example` — ver ficheiro; comentários *why*; documentado em `docs/`.
- `alembic.ini` — ver ficheiro; comentários *why*; documentado em `docs/`.

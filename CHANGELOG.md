# Changelog

All notable changes. Conventional Commits. Semantic Versioning.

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

## [Unreleased]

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

# Changelog

Todas as mudanças notáveis. Keep a Changelog; reconstruído do histórico git; **nada inventado**; ver `docs/hardening/REPORT.md`. Versões reais (`__version__=0.5.0`, dynamic version; dist editable re-resolve após install). O detalhe completo das versões mais recentes está em `CHANGELOG.md` (raiz).

## [0.5.0] — 2026-12-12

**NOT production ready.** B8 / Fase 4 continua HUMAN-BLOCKED (0/40 `human_verified`). Auditoria swarm em três ondas (auditoria, verificação adversarial, cobertura): ~100 defeitos corrigidos em retrieval temporal, ingestão, API/auth, DB/migrações, gates e infra; cobertura de linhas+ramos a **100%** com gate elevado (`fail_under=100`). Migração `012_tenant_fk_privileges`: FKs compostas por tenant, revogação de `TRUNCATE` do papel `app`, trigger de `TRUNCATE` no `audit_log`, índices únicos de backstop — **executar `alembic upgrade head` ao implantar**. Destaques: documentos expirados já não casam no futuro (`eff_valid_to`), purga de snapshots só após commit, `GET /contradictions` sem 500, listener de tenant cobre subqueries e DML em massa, CLI `search`/`contradictions` funcionais contra as rotas reais, imagem Docker de produção sem dependências de desenvolvimento.

## [0.4.0] — 2026-12-10

**NOT production ready.** B8 / Fase 4 continua HUMAN-BLOCKED (0/40 `human_verified`). Escala + endurecimento de produção: pesquisa temporal passa a executar a janela de crença dentro do SQL de ranking (CTE partilhada, híbrido em dois ramos com top-K por ramo); migração `011_tenant_known_index`. Produção exige RLS, rate limiting e chave de métricas quando `/metrics` está exposto; JWKS apenas HTTPS (exceção loopback) com limite de staleness; chave API read-only opcional; `/metrics` autenticado quando configurado. Ingestão limitada por `PALIMPSESTO_MAX_INGEST_BYTES`, OCR com limites de páginas/bytes, raiz de ingestão por tenant (`data/<tenant>/incoming`) e snapshots prefixados por tenant. Correção: o tripwire de password de produção casava com `"postgres"` no próprio esquema do URL.

## [0.3.0] — 2026-12-10

**NOT production ready.** B8 / Fase 4 continua HUMAN-BLOCKED (0/40 `human_verified`). Ciclo de auditoria multi-agente: correções bitemporais (versões futuras já não fecham a crença atual; `eff_valid_to` com sucessor), crash da pesquisa híbrida com chunks sem embedding, retenção não propõe documentos com versão viva, apagamento também remove snapshots, dedupe/savepoints de contradições, circuit breaker (trial half-open), ingestão por ficheiro em savepoint, limpeza de snapshots stat-guarded, rate-limit fail-open com Redis em baixo, métricas com cardinalidade limitada, Graph com streaming e redirects com auth removida por origem; ganhos de desempenho medidos (NumPy em candidatos ~50×, alinhamento BLAS). Migração `010_contradiction_indexes`.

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

## [0.1.4] — 2026-12-04 (não pronto para produção)
- WP1 + fixups + WP2 + WP-docs.

## [Unreleased]
### Added (documentation-only WP-docs)
- Full senior-level docs site (`mkdocs`, strict, PT-PT); ADR index; generated `reference/configuration.md` + `docs/openapi.json` + `MODULE_MAP.md`; diagrams (C4/ERD/sequence/state); `FINDINGS.md`/`QUESTIONS.md`; docs tooling (`check_docs_only`,`gen_*`); CI `docs` job; ruff D + pydoclint + interrogate 100%; **no behavior change**.
### WP1/WP2 (código; ver REPORT §9/§10)
- auth (`none|api_key|oidc`, OIDC/JWKS, RBAC), tenant 3-layer + RLS fail-closed + `rls_bypass` + `migrator`/`app`, `require_rls`, Python3.12/3.13, fastapi pin, B110, `SELECT 1`, migration `003`+`004`.
- CORS allowlist prod; rate-limiting; `pip-audit --skip-editable`.

## v0.1.3
- release baseline (see git tag/REPORT).

## v0.1.2
- optional API-key. (then WP1...)

## v0.1.0
- initial temporal knowledge base.

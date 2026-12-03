# Changelog

All notable changes. Conventional Commits. Semantic Versioning.

## [Unreleased]

Pronto para **v0.1.3** (após merge).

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

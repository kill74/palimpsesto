# Palimpsesto

**English** | [Português (PT-PT)](README.pt-PT.md)

[![CI](https://github.com/kill74/palimpsesto/actions/workflows/ci.yml/badge.svg)](https://github.com/kill74/palimpsesto/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) [![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml) [![Branch coverage gate: 100%](https://img.shields.io/badge/branch%20coverage%20gate-100%25-success.svg)](pyproject.toml)

**A temporal-memory knowledge base for versioned documents.**

Palimpsesto answers not only what documents say, but what they said on a specific date, what changed between versions, and where sources contradict each other. Every answer is grounded in document, version, section, page and validity date. When evidence is insufficient, Palimpsesto refuses to guess.

- **Temporal Q&A** — retrieve the rule that was in force on a given date.
- **Semantic version comparison** — identify changes in meaning, not just text.
- **Contradiction detection** — find conflicting sources valid at the same time.
- **Source-grounded answers** — citations, confidence, warnings and explicit refusal.
- **Privacy by default** — local models and configured services only.
- **European Portuguese first** — PT-PT output and configurable, vendor-neutral components.

A conventional RAG system can retrieve an outdated passage or overlook conflicting documents. Palimpsesto models document versions as timelines, making time and provenance part of retrieval and reasoning.

```console
$ palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
25 dias úteis (Regulamento de Férias, v2, §3.1, em vigor desde 2024-09-01).
Aviso: o Manual do Colaborador (v4, p. 12) indica 22 dias. Possível contradição.
```

![Synthetic terminal demo: as-of answer with a contradiction warning, a semantic diff, and a refusal when evidence is insufficient](docs/assets/demo.gif)

## Contents

- [Capabilities and status](#capabilities-and-status)
- [Architecture and temporal model](#architecture-and-temporal-model)
- [Technology stack](#technology-stack)
- [Project structure](#project-structure)
- [Requirements and installation](#requirements-and-installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [API and CLI](#api-and-cli)
- [Data model](#data-model)
- [Security and limitations](#security-and-limitations)
- [Evaluation and testing](#evaluation-and-testing)
- [Development and deployment](#development-and-deployment)
- [Roadmap](#roadmap)
- [Contributing and license](#contributing-and-license)

## Capabilities and status

Status reflects `main` and the current CI state.

| Area | Capabilities | Status |
|---|---|---|
| **Versioned ingestion** | SHA-256 content hashes, immutable snapshots, version numbers, validity intervals, optional `--version-no`, `supersedes_id`, ingestion timestamps, per-chunk embeddings. PDF, DOCX, Markdown, text, HTML. Multipart upload endpoint; local-folder connector; watch-folder polling ingest (2-poll stability). | Implemented |
| **Temporal retrieval** | Hybrid Portuguese BM25 (`tsvector`/`ts_rank`) and pgvector cosine, filtered by `as_of`+`known_as_of` (search/ask/diff/contradictions/supersedes, ADR 0003); `hybrid_alpha`, `min_score`, `top_k`, alignment mode; BM25/positional fallbacks. | Implemented |
| **Grounded Q&A** | Ollama LLM, delimited excerpts, source/version/section/page/date citations, `confidence`, warnings for multiple versions and contradictions, prompt-injection safeguards, excerpt fallback. | Implemented |
| **Semantic diff** | Section alignment (cosine + `linear_sum_assignment`, positional fallback); `inalterada`, `adicionada`, `removida`, `alterada_no_significado`, `reformulada_mesmo_significado`; SHA-256; numeric/date/negation rules; symmetric NLI; grounded summaries; date-based resolution (`as_of_a`/`as_of_b`, ADR 0003 addendum). | Implemented |
| **Substitution** | `supersedes` candidate detection (title, similarity, dates, `revoga`/`altera`/`substitui`/`em vez de`); scored suggestions, never applied automatically. | Implemented |
| **Contradictions** | Time-valid, cross-document candidates; `nli_only`/`rules_only`/`hybrid`; symmetric NLI; numeric rules; hard negatives; batching; cache; review state machine; API + Q&A warnings. | **B1–B7 implemented; B8 awaits `human_verified` data (0/40)** |
| **Connectors** | Local folders (v1). SharePoint / Microsoft Graph (delta sync, wired into ingest). | Local v1; SharePoint v2; live Graph tenant **NOT_VERIFIED** |
| **Evaluation** | Reproducible baselines B0–B3, seeded runs, bootstrap 95%, `eval_runs`; diff / contradiction / NLI-backend tools; LLM-**silver** and **constructed** exploratory sets. | Pipeline implemented; silver + constructed available; real B8 evaluation requires human-verified gold |
| **Data acquisition** | Manifest-validated fetch (licence/PII gates), seeded document selection, independent change miner, constructed temporal QA. | Implemented for sources with verifiable licences |

### NLI backends

The shared `NLIClassifier` protocol (`llm/nli.py`) returns `NLIResult(label, score, raw_label, nli_status)`:

- **`TransformersNLIClassifier`**: `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`, multilingual XNLI, CPU inference; install `.[nli]`.
- **`OllamaNLIClassifier`**: configured Ollama model, deterministic calls, robust JSON.
- **`FakeNLI`**: test backend.

Configure `nli_backend` + `nli_model`, or `build_nli_classifier(...)`. Cache `(sha256, sha256, model)`; `predict_batch`. If a backend cannot answer, `nli_status=unavailable` is **explicit — never silent `neutral` or zero contradictions.**

**Input chunking.** `split_sentences` splits long excerpts at sentence boundaries; overlong sentences are whitespace-aware wrapped, and individual words longer than `max_chars` are hard-sliced.

### Answer contract

Responses include `answer`, `as_of`, `confidence` (`high`, `low`, `no_evidence`), `sources[]`, `warnings[]`, `metadata`. Sources carry document, version, section, page, validity dates, excerpt. No sufficient source → `no_evidence` + refusal, not an invented answer. Missing NLI → `unavailable`; absent evaluation cases → `N/A`, never `0.0`.

## Architecture and temporal model

```mermaid
flowchart TD
    A[Local folder / SharePoint connector] --> B[Ingestion: hash + snapshot + embeddings]
    B --> C[Parsing + chunking + version metadata]
    C --> D[(PostgreSQL 16 + pgvector)]
    D --> E[Temporal retrieval: as_of]
    E --> F[Semantic diff]
    E --> G[Contradiction candidates]
    G --> H[Multilingual NLI]
    H --> I[Human review]
    E --> J[Grounded answers + warnings]
    E --> S[Substitution suggestions]
    F --> K[FastAPI + Typer CLI]
    I --> K
    J --> K
    S --> K
```

The application is layered, typed, asynchronous (FastAPI, asyncpg, SQLAlchemy 2 async), small functions, `mypy --strict`. **No network beyond configured services.** 

### Bitemporal data

- **Valid time** `valid_from`, `valid_to`: when a rule was in force; queried with `as_of`.
- **Transaction time** `ingested_at`: when Palimpsesto learned a version.

A version is valid on date `d` when `valid_from <= d AND (valid_to IS NULL OR d < valid_to)`. Revoked excluded. `as_of` exclusive upper bound.

> `as_of` filtering is implemented. `ingested_at` is stored. `known_at` ("what the system knew on a date") is implemented as the `known_as_of` filter on `/search`, `/ask`, `/diff`, the `/contradictions` list and `/supersedes/suggestions` (ADRs 0002/0003; omitting it keeps legacy content-based diff resolution). An explicit `valid_to` set at creation is reconstructed as open for times before a later supersede (documented approximation).

### State machines

- **Version:** `agendada → vigente → substituida | revogada`.
- **Contradiction:** `candidata → descartada | pendente → confirmada | rejeitada → resolvida`. Invalid transitions → error; `confirmada → pendente` reopen; `resolvida` when version no longer valid.

## Technology stack

| Layer | Technologies |
|---|---|
| **Language / API** | Python 3.12, FastAPI, Pydantic v2, pydantic-settings |
| **CLI** | Typer, Rich |
| **Database** | PostgreSQL 16, pgvector, SQLAlchemy 2 async, Alembic |
| **Drivers** | asyncpg, psycopg2 (Alembic), greenlet |
| **Embeddings** | Ollama `bge-m3` (1024-dim, multilingual), pgvector cosine |
| **LLM** | Ollama `qwen2.5` (configurable) |
| **NLI** | Transformers, PyTorch CPU, multilingual mDeBERTa/XNLI; Ollama alternative |
| **Diff / numerics** | SciPy (`linear_sum_assignment`), NumPy |
| **Parsing** | pdfplumber, python-docx, Markdown, text |
| **Quality / tests** | pytest, pytest-asyncio, Ruff, mypy strict, pre-commit |
| **Infrastructure** | Docker, Docker Compose, GitHub Actions |
| **Evaluation** | reproducible pipeline, fixed seeds, bootstrap CIs |

SharePoint and Rust are future options, not current dependencies. `pdfplumber` is used for PDF parsing.

## Project structure

```text
palimpsesto/
├── PALIMPSESTO.md              # Original specification
├── AGENTS.md                   # Coding-agent rules
├── README.md (EN) / README.pt-PT.md / CHANGELOG.md / LICENSE
├── Makefile                    # Setup, tests, lint, evaluation
├── Dockerfile / docker-compose.yml
├── pyproject.toml / alembic.ini / .env.example
├── alembic/                    # Migrations 001–011 (004 = row-level security)
├── src/palimpsesto/
│   ├── api/                    # FastAPI routes + schemas
│   ├── cli/                    # Typer commands
│   ├── connectors/             # Local folder connector
│   ├── ingest/                 # Hashing, snapshots, parsing, chunking
│   ├── retrieval/              # Hybrid temporal search
│   ├── temporal/               # Alignment, diff, summaries, supersedes
│   ├── contradictions/         # Detection, candidates, review states
│   ├── llm/                    # Ollama + NLI backends
│   ├── db/                     # SQLAlchemy models + sessions
│   └── config.py
├── benchmark/                  # Gold data, guidelines, evaluation scripts
├── scripts/                    # data/ fetchers+miner, eval/ silver tooling
├── tests/                      # Unit, API, integration
├── docs/                       # Pages, report, limitations, data/ + eval/ datasheets
├── examples/                   # Synthetic versioned holiday-policy example
├── .github/workflows/          # CI + Pages
└── data/                       # Local snapshots + fetched corpus (gitignored)
```

## Requirements and installation

**Required:** Python 3.12+, PostgreSQL 16 + pgvector, network to configured services. Docker Compose recommended. **Local AI:** Ollama + pull `bge-m3`. LLM optional (excerpt/refusal fallbacks).

**Optional extras:** `.[nli]` (Transformers + PyTorch CPU); `.[dev]`; `greenlet`/`aiosqlite`.

### Get started

```bash
git clone https://github.com/kill74/palimpsesto.git
cd palimpsesto
```

**Option A — Docker Compose (recommended)**

```bash
make up
ollama pull bge-m3
ollama pull qwen2.5:0.5b      # optional Q&A / Ollama NLI
```

```bash
docker compose up -d db ollama
docker compose up -d api
ollama pull bge-m3
```

**Option B — Local development**

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"        # + ".[nli]"
docker compose up -d db ollama
make setup-db                  # alembic upgrade head
ollama pull bge-m3
```

Schema via **Alembic only**. `docker-init.sql` enables `pgvector`. Migrations 001–011: `002_contradictions_phase3` additive nullable; `003_tenant_id`; `004_rls` (row-level security); `005_timestamps_not_null`; `006_known_time`; `007_audit_log`; `008_sync_state`; `009_chunk_provenance`; `010_contradiction_indexes`; `011_tenant_known_index`.

**Verify:** `make test`, `make lint`, `make test-integration`, `palimpsesto health`, `curl localhost:8000/health`, `http://localhost:8000/docs`.

## Configuration

Loaded from `.env` + env; **prefix `PALIMPSESTO_`.** `.env.example`. **Never commit secrets.**

| Variable | Default | Purpose |
|---|---|---|
| `PALIMPSESTO_DATABASE_URL` | `postgresql+asyncpg://palimpsesto:palimpsesto_dev@localhost:5432/palimpsesto` | PostgreSQL (Compose `@db`; Alembic→psycopg2) |
| `PALIMPSESTO_OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama |
| `PALIMPSESTO_EMBEDDING_MODEL` | `bge-m3` | Embeddings |
| `PALIMPSESTO_EMBEDDING_DIM` | `1024` | vector dims |
| `PALIMPSESTO_LLM_MODEL` | `qwen2.5:14b` | LLM (Compose `qwen2.5:0.5b`) |
| `PALIMPSESTO_LLM_TEMPERATURE` | `0.1` | `0.0` honored for deterministic calls |
| `PALIMPSESTO_LLM_MAX_TOKENS` | `1024` | output tokens |
| `PALIMPSESTO_NLI_BACKEND` | `transformers` | `transformers\|ollama\|fake` |
| `PALIMPSESTO_NLI_MODEL` | `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` | NLI model |
| `PALIMPSESTO_RETRIEVAL_TOP_K` | `10` | results |
| `PALIMPSESTO_RETRIEVAL_MIN_SCORE` | `0.3` | min score |
| `PALIMPSESTO_HYBRID_ALPHA` | `0.5` | 0=BM25, 1=vector |
| `PALIMPSESTO_CONTRADICTION_THRESHOLD` | `0.7` | detection threshold |
| `PALIMPSESTO_DIFF_MIN_SIMILARITY` | `0.3` | section alignment |
| `PALIMPSESTO_DATA_DIR` | `./data` | snapshots |
| `PALIMPSESTO_CONTACT` | `palimpsesto@example.invalid` | Contact in the data-fetch `User-Agent` (placeholder; set a real one) |
| `PALIMPSESTO_LOG_LEVEL` | `INFO` | logging |
| `PALIMPSESTO_NOTIFICATION_WEBHOOK_URL` | _(empty)_ | Outbound webhook URL for `version.created`/`contradiction.created` events; empty disables notifications |
| `PALIMPSESTO_NOTIFICATION_WEBHOOK_SECRET` | _(empty)_ | Optional HMAC-SHA256 signing secret (`X-Palimpsesto-Signature`) |
| `PALIMPSESTO_NOTIFICATION_WEBHOOK_TIMEOUT_S` | `5.0` | Webhook POST timeout (s); failures are logged, never raised |
| `PALIMPSESTO_NOTIFICATION_EVENTS` | _(empty)_ | Comma-separated event allow-list; empty means all events |

`nli_backend=ollama` uses configured LLM; `fake` for tests. `POSTGRES_PASSWORD` for Compose. Unavailable NLI → `unavailable`. Notifications are best-effort: failures are logged and never fail the request.

## Usage

### 1. Ingest versioned documents (synthetic §5 example)

```bash
palimpsesto ingest ./examples/ferias_v1.md --doc "Regulamento de Férias" --valid-from 2023-01-01 --valid-to 2024-08-31
palimpsesto ingest ./examples/ferias_v2.md --doc "Regulamento de Férias" --valid-from 2024-09-01 --valid-to 2025-08-31
palimpsesto ingest ./examples/ferias_v3.md --doc "Regulamento de Férias" --valid-from 2025-09-01
palimpsesto ingest ./examples/manual_colaborador_v4.md --doc "Manual do Colaborador" --valid-from 2024-01-01 --version-no 4
palimpsesto ingest ./docs/ --doc "Regulamento de Férias" --valid-from 2024-09-01 --source-uri <uri> [--valid-to YYYY-MM-DD]
```

### 2. Ask, search, compare, review

```bash
palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
palimpsesto ask "Qual é a política de teletrabalho?"           # no_evidence
palimpsesto search "dias úteis" --as-of 2025-03-01 --top-k 10
palimpsesto diff "Regulamento de Férias" --from 1 --to 2
palimpsesto diff "Regulamento de Férias" --from 2 --to 3 --verbose
palimpsesto contradictions list --status pendente
palimpsesto contradictions confirm --id 1
palimpsesto contradictions reject --id 1
palimpsesto health
```

Dates ISO `YYYY-MM-DD`; `--from`/`--to` version numbers. No evidence → `no_evidence`.

## API and CLI

Base `http://localhost:8000`. `/docs`.

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/`, `/health` | root; service + DB health |
| `POST` | `/documents` | create `{title, source_uri?}` |
| `GET` | `/documents`, `/documents/{id}` | list/retrieve (`skip`,`limit`) |
| `POST` | `/documents/{id}/versions` | add `{version_no, valid_from, valid_to?, file_path}` |
| `POST` | `/documents/{id}/versions/upload` | multipart upload (`file`, `version_no`, `valid_from`, `valid_to?`) staged into the tenant incoming root → same pipeline (editor) |
| `GET` | `/documents/{id}/versions`, `/documents/{id}/versions/{vid}` | list/retrieve versions |
| `GET` | `/documents/{id}/timeline` | versions with valid+known intervals, status, supersession |
| `POST` | `/documents/{id}/versions/{vid}/revoke`, `.../reactivate` | withdraw (`revogada`, status-only) / restore a version (editor) |
| `DELETE` | `/documents/{id}` | delete cascade |
| `GET` | `/search` | hybrid temporal (`q`,`as_of`,`top_k`,`min_score`,`hybrid_alpha`) |
| `POST` | `/ask` | `{question, as_of?, confidence_threshold?}` → grounded answer |
| `GET`, `POST` | `/diff` | semantic diff by `from`,`to` **or** `as_of_a`,`as_of_b` (`known_as_of?` belief-scopes resolution, ADR 0003) |
| `POST` | `/evidence` | hash-sealed evidence pack `{question, as_of?, known_as_of?, top_k?, min_score?, hybrid_alpha?}` (verify offline with `scripts/verify_evidence_pack.py`) |
| `GET` | `/supersedes/suggestions` | replacement candidates (`known_as_of?`) |
| `GET` | `/contradictions` | `status`,`as_of`,`known_as_of`,`skip`,`limit` |
| `GET` | `/contradictions/{id}` | retrieve |
| `PATCH` | `/contradictions/{id}` | `{status, reviewed_by?}`; invalid→409 |
| `DELETE` | `/contradictions/{id}` | delete |

`POST /ask`: `answer`,`as_of`,`confidence`,`sources[]`,`warnings[]`,`metadata`. **Diff** `ChangeResponse[]`: `change_type`,`section_a/b`,`similarity`,`nli_ab`,`nli_ba`,`nli_score*`,`nli_available`,`nli_status`,`summary`,`excerpt_before/after`,`alignment_mode`,`is_metadata`,`summary`. 

### CLI

```text
palimpsesto ingest <path> --doc <title> --valid-from <YYYY-MM-DD> [--valid-to] [--source-uri] [--version-no]
palimpsesto ask <question> [--as-of <YYYY-MM-DD>]
palimpsesto search <query> [--as-of] [--top-k] [--min-score]
palimpsesto diff <doc-title> (--from <n> --to <n> | --as-of-a <date> --as-of-b <date>) [--known-as-of <datetime>] [--verbose]
palimpsesto watch <folder> --doc <title> --valid-from <YYYY-MM-DD> [--valid-to] [--interval <seconds>]
palimpsesto versions {revoke,reactivate} <doc-title> --version <n>
palimpsesto documents {list,show,timeline} [<doc-title>]
palimpsesto contradictions {list,confirm,reject} [--id] [--status] [--verbose]
palimpsesto health
```

## Data model

PostgreSQL; **schema only via Alembic.** Portuguese `tsvector` + trigger; `vector(1024)`; `version_status`/`contradiction_status` enums (`values_callable`).

```text
documents(id, title, source_uri, created_at, updated_at)
document_versions(id, document_id, version_no, content_hash, valid_from, valid_to,
    ingested_at, supersedes_id, status, raw_path)
chunks(id, version_id, section, position, page, text, embedding vector(1024), tsv tsvector)
contradictions(id, chunk_a, chunk_b, nli_score, nli_label, status, reviewed_by, reviewed_at,
    created_at, updated_at, nli_status, mode, nli_score_ab, nli_score_ba, as_of, signals JSONB)
eval_runs(id, config_json, metrics_json, git_sha, created_at)
alembic_version
```

```mermaid
erDiagram
    documents ||--o{ document_versions : has
    document_versions ||--o{ chunks : has
    document_versions }o--o| document_versions : supersedes
    chunks ||--o{ contradictions : chunk_a
    chunks ||--o{ contradictions : chunk_b
```

`version_status ∈ {agendada, vigente, substituida, revogada}`. `contradiction_status ∈ {candidata, pendente, confirmada, rejeitada, descartada, resolvida}`.

## Security and limitations

### Security

- **Local-first privacy:** local models, no telemetry, no calls beyond configured services. 
- **Prompt-injection resistance:** documents delimited as data, never instructions; LLM no tools; cannot override NLI status/grounding. **tsquery sanitization.** 
- **Path traversal protection:** `POST /documents/{id}/versions` `file_path` resolved + must be within ingest data directory. 
- **Numeric grounding:** generated summary numbers checked against source excerpts. 
- **Secrets:** `.env`/keys not committed; `PALIMPSESTO_*`; secure DB creds; `.gitignore`. 
- **DB safety:** Alembic; `002` additive; `valid_to>valid_from`. 

**Autenticação/autorização (WP1, opt-in):** `PALIMPSESTO_AUTH_MODE=none|api_key|oidc` (default `none`, retrocompatível; `none` recusado em `PALIMPSESTO_ENVIRONMENT=production`). `api_key` exige `PALIMPSESTO_API_KEY`; `oidc` valida JWT contra JWKS (`iss`/`aud`/`exp`, allow-list de algoritmos — `none` nunca aceite, cache TTL + refresh limitado + serve-stale). RBAC fail-closed: `admin>editor>reader`, registry explícito endpoint→role; só `/` e `/health` são públicos. `PALIMPSESTO_REQUIRE_AUTH` legado → `api_key`. **Não expor API/`/docs` publicamente sem auth + restrição de rede.** CORS `*` default; configurar. Sem certificação de compliance. Ver `docs/adr/` e `.env.example`.

**Isolamento multi-tenant (3 camadas, WP1):** `tenant_id` em documents/document_versions/chunks/contradictions (migração `003`, backfill `default`) e eval_runs (migração `013`); camada 1 filtro ORM `tenant_id` injectado; camada 2 `tenant_id` preenchido nos inserts + cláusula estática em SQL raw; **camada 3 PostgreSQL row-level security** (migração `004_rls`, `tenant_isolation` + FORCE, GUC transacional `app.tenant_id`). **Produção:** usar role PostgreSQL **não-superuser** (RLS inerte para superusers/BYPASSRLS) + `PALIMPSESTO_REQUIRE_RLS=true` (fail-fast). `PALIMPSESTO_DEFAULT_TENANT=default`.

### Known limitations

- `as_of` and `known_as_of` (`/search`, `/ask`) implemented; `known_as_of` not exposed on diff/contradiction endpoints; historical reconstruction approximates explicit `valid_to` (ADR 0002). 
- Alignment **1↔1** for classification; split/merge **1→N / N→1 tracked** as metadata (`match_kind`/`group_id`, rename detected), not fused N:M classification. 
- Numeric regex not total; numeric grounding necessary-not-sufficient. 
- NLI not guaranteed available/correct; `nli_status=unavailable`. 
- No embeddings → `positional`; similarity not type guarantee. 
- Renamed section→add+remove; `section=None`; metadata noise. 
- OCR is opt-in (`[ocr]` extra / `Dockerfile.ocr`); real-world accuracy NOT verified (synthetic control only). SharePoint v2 is wired into ingest; live Graph tenant NOT verified. 
- **B8 / Phase 4 remains HUMAN-BLOCKED: 0/40 `human_verified`. Not production.** Silver (LLM-annotated) and constructed results exist but are **NOT B8**. 
- Hybrid thresholds uncalibrated without gold (calibration = proxy only); summary may fall back. 

See `docs/LIMITATIONS.md`, `docs/limitations.yaml`, `docs/data/DATASHEET.md`, `docs/eval/RESULTS.md`.

## Evaluation and testing

Real annotated gold; **never invent benchmarks.** Tests ≠ accuracy. Seeds `42` / `[42,43,44]`.

| Command | Purpose | Data |
|---|---|---|
| `make eval-diff` | diff P/R/F1 + alignment; `--nli real\|fake` | `diff_gold.yaml` |
| `make eval-contradictions` | per-label, dev-selected threshold→test, per-model, **bootstrap 95%** | `contradiction_gold.yaml` **≥40 human-verified** |
| `make eval-nli` | Transformers vs Ollama: agreement, kappa, runtime | eval set |
| `make eval` | Fase4 B0–B3, 3 seeds, bootstrap, `eval_runs`, accuracy not fabricated | `questions.yaml` |
| `make eval-contradictions-silver` | SILVER (LLM-annotated) — NOT B8: P/R/F1+CIs, coverage, `calibrated=proxy` | `data/silver/contradictions.silver.yaml` |
| `make eval-constructed` | CONSTRUCTED — NOT B8: retrieval-level metrics on temporal QA | `data/benchmark/questions.draft.yaml` |
| `make data-fetch` | verify fetched corpus hashes against the manifest (drift → error) | `data/manifest.yaml` |
| `make annotate-contradictions` | human review (resumable, blind mode); writes `human_verified` only | DA2 candidates |
| `make annotate-sample` | stratified blind 40-item sample from silver for human validation | silver set |

Threshold on **dev**, never test. Synthetic only smoke. Missing gold → `blocked`/`N/A`. `make benchmark-draft`, `make contradiction-draft`, `make contradiction-synthetic-smoke`. `benchmark/annotation_guidelines.md`, `docs/report.md`, `docs/LIMITATIONS.md`.

### Data and annotation status (honest)

Evaluated on an LLM-annotated silver-standard set (n=54 silver of 160 annotated; 106 `needs_human`; strict agreement policy; controls passed) and on a constructed temporal benchmark (n=150); **human validation of a random sample is pending**. The silver annotators are LLMs, not humans, and are not model-independent. Sources: Portuguese Wikipedia dumps (CC BY-SA); EUR-Lex, DRE and ASSIN are unused pending verifiable licences (`docs/QUESTIONS.md` Q13–Q17). Nothing here counts as B8: **0/40 `human_verified`**.

### Tests and quality

```bash
make test              # no real DB/Ollama
make test-unit         # exclude integration
make test-integration  # real Docker; no mocks
make test-cov
make typecheck         # mypy strict
make lint              # ruff + mypy
```

**1600+ unit tests passed, 6 skipped** (integration tests run in CI against real PostgreSQL). Hermetic DB; `FakeNLI`; mocks. Unit-only branch-aware coverage **100%**, `fail_under=100`. Mutation testing on `temporal/classify.py`: 77.12% raw killed, **92.07% adjusted** after 44 mechanically proven annotation-only exclusions (`scripts/annotation_mutants.py`).

## Development and deployment

### Development

```bash
make install format lint typecheck
make migrate migrate-down
make migrate-revision msg="describe change"
make seed pre-commit
```

Typed simple code, `mypy --strict`, `ruff`, **conventional commits**, feature branch (not `main`). **Schema via Alembic + discuss.** `docs/limitations.md`. Synthetic labelled.

### Deployment

```bash
docker compose up -d
alembic upgrade head
uvicorn palimpsesto.api.main:app --host 0.0.0.0 --port 8000
```

Compose `db`+`ollama`+`api`. Docker `pip install -e .[dev]`. CI image + tests-in-Docker. **GitHub Pages** `docs/index.html` (`main`/`docs`) `https://kill74.github.io/palimpsesto/`. 

**Production (not shipped):** auth, restrictive CORS, secrets manager, backups, structured logging, rate limits, TLS, monitoring (NLI), model provisioning, `local_files_only`, HA/observability. Not production-grade.

### Performance and scalability

BM25 GIN; pgvector `ivfflat`; `linear_sum_assignment`; candidate filter + `max_pairs`; async pool; `predict_batch`; NLI cache. **No measured benchmarks published;** `make eval` p50/p95 when run. 

## Roadmap

See `PALIMPSESTO.md` §15 + `CHANGELOG.md`. 

- **Completed:** F1; F2/2.5; F3 B1–B7; F4 pipeline; F5; lint; Docker; CI; Pages; v0.1.0; SharePoint v2; `known_at`; OCR (opt-in). 
- **In progress:** B8 harness (needs human-verified data); live SharePoint/Graph verification. 
- **Available now (NOT B8):** real PT-PT corpus pipeline; LLM-silver standard (54 `llm_silver` / 106 `needs_human`, controls passed); constructed temporal QA (150 items, exploratory eval); blind 40-item human-validation sample.
- **Requires human-verified data:** B8 `contradiction_gold.yaml` ≥40 (`human_verified`); `questions.yaml`; real `make eval`. 
- **Further:** fused N:M classification (split/merge already tracked as metadata); offline mDeBERTa; per-user; Rust `PyO3`. 

## Contributing and license

Contributions welcome. Branch `main`, never directly; `pip install -e ".[dev,nli]"`; `make test && make lint && make test-integration`; schema via Alembic + discuss; no invented eval; `synthetic`; `docs/limitations.md`; PR. 

**MIT** © Palimpsesto. 

Built with Python, FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL, pgvector, asyncpg, Typer, Rich, SciPy, NumPy, pdfplumber, python-docx, Ollama, Hugging Face Transformers, mDeBERTa/XNLI, `bge-m3`, pytest, Ruff, mypy. `PALIMPSESTO.md`. `github.com/kill74/palimpsesto`. RQ1–RQ3, B0–B3, §13. PT-PT. 

### Quick smoke test

```bash
make up && ollama pull bge-m3 && make migrate
palimpsesto ingest ./examples/ferias_v1.md --doc "Regulamento de Férias" --valid-from 2023-01-01
palimpsesto ingest ./examples/ferias_v2.md --doc "Regulamento de Férias" --valid-from 2024-09-01
palimpsesto ask "Quantos dias de férias?" --as-of 2025-03-01
palimpsesto diff "Regulamento de Férias" --from 1 --to 2 --verbose
make test && make lint && make test-integration && make eval-diff
```

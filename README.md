# Palimpsesto

**A temporal-memory knowledge base for versioned documents.**

Palimpsesto answers questions about what documents said **on a concrete date**, what **changed** between versions, and where sources **contradict** each other — always with **source, version, section, page, and validity date**, **refusing without evidence**, **private by default**, in **European Portuguese (PT-PT)**.

A conventional RAG treats all excerpts as a flat set: it answers with the wrong version, does not warn on contradictions, and cannot say what changed. Palimpsesto models each document as a **bitemporal timeline of versions** with validity intervals and uses that structure to answer, compare, and audit.

```console
$ palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
25 dias úteis (Regulamento de Férias, v2, §3.1, em vigor desde 2024-09-01).
Aviso: o Manual do Colaborador (v4, p. 12) indica 22 dias. Possível contradição.
```

---

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Architecture](#architecture)
- [Temporal Model](#temporal-model)
- [Technology Stack](#technology-stack)
- [Project Structure](#project-structure)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [API Reference](#api-reference)
- [CLI Reference](#cli-reference)
- [Data Model](#data-model)
- [Security](#security)
- [Evaluation and Honesty](#evaluation-and-honesty)
- [Testing](#testing)
- [Development](#development)
- [Deployment](#deployment)
- [Performance and Scalability](#performance-and-scalability)
- [Limitations and Known Issues](#limitations-and-known-issues)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)
- [Acknowledgements and References](#acknowledgements-and-references)

---

## Overview

### Problem statement

Policies, contracts, and regulations change. Old and new versions coexist in folders and SharePoints. Conventional RAG cannot answer **"what was the rule in March 2025?"**, cannot tell whether two in-force sources **contradict**, and cannot produce **what changed**. Stale or conflicting evidence yields confidently wrong answers.

### Objectives

- **Point-in-time ("as of") questions.** "What was the rule in March 2025?"
- **Semantic diff** between versions (meaning, not just text).
- **Contradiction detection** between sources in force at the same time.
- **Substitution** suggestions (`supersedes`) between documents.
- **Private by default** (RGPD/GDPR): local models, nothing leaves the machine without explicit configuration; **nothing external beyond configured services** (PostgreSQL, Ollama, Hugging Face cache).
- **European Portuguese (PT-PT)** first; configurable models; **no single vendor lock-in**.
- **Reproducible evaluation** with annotated benchmarks; **no invented data**.

### Non-goals (v1)

Web UI, multi-tenant, **OCR**, editing documents, per-user permissions (v2), fine-tuning, SharePoint (v2), Rust diff engine (v3 optional).

### Output

Answers carry `answer`, `as_of`, `confidence ∈ {high, low, no_evidence}`, `sources[]` (document, version, section, page, valid_from/valid_to, excerpt), `warnings[]`, `metadata`. **`no_evidence` = refusal without sufficient evidence.** **No source ⇒ refusal.** `nli_status=unavailable` is **explicit, never** reported as zero results; `N/A` (not `0.0`) when no cases.

---

## Key Features

Implemented unless noted. Status reflects `main` + CI green.

| # | Feature | What it does | Status |
|---|---|---|---|
| **F1** | Versioned ingestion | SHA-256 `content_hash` + snapshot per version; `valid_from`/`valid_to`; `version_no`; optional `--version-no`; `supersedes_id`; `ingested_at`; **embeddings per chunk** (graceful); PDF/DOCX/Markdown/text; `connectors/` (local v1; SharePoint v2) | Implemented |
| **F2** | Temporal search | Hybrid **BM25 (`tsvector`, `ts_rank`, Portuguese)** + **pgvector cosine** + `as_of`; `hybrid_alpha`; `min_score`; `top_k`; `alignment_mode`; `or→if None`; fallback BM25/positional | Implemented |
| **F3** | Q&A with sources | LLM (Ollama, temp 0) + delimited excerpts; cite source/version/section/page/date; **refusal without evidence**; `confidence`; **`warnings`** (multiple versions + **pendente/confirmada contradictions**); **prompt-injection-safe**; LLM fallback to excerpts | Implemented |
| **F4** | Semantic diff | `align_sections` reconstruction + `scipy.linear_sum_assignment` + cosine + `min_similarity` + positional fallback; **`ChangeType`**: `inalterada`, `adicionada`, `removida`, `alterada_no_significado`, `reformulada_mesmo_significado`; sha256 `inalterada`; regex **numbers/dates/negation** + PT number-words + `úteis↔corridos`; **symmetric NLI**; `summarize` + **numeric grounding**; `similarity`, `nli_ab`, `nli_ba`, `nli_score*`, `nli_available`, `nli_status`, `alignment_mode`, `is_metadata`; `eval_diff` | Implemented |
| **F5** | Substitution | `find_supersedes_candidates`; `/supersedes/suggestions`; `supersedes_id`; **suggestion + score, never automatic**; signals (title, similarity, dates, PT `revoga/altera/substitui/em vez de`) | Implemented |
| **F6** | Contradictions | `find_candidates` (`as_of`, **vigent**, **cross-doc**, top-k + `max_pairs`, `min_similarity`); `detection_mode ∈ {nli_only, rules_only, hybrid}`; **symmetric NLI**; numeric rule; hard-negative; `predict_batch`; cache `(sha256,sha256,model)`; `nli_status=unavailable` **never 0**; `nli_score`,`nli_score_ab/ba`,`signals`,`as_of`,`mode`; **state machine §7**; `GET/PATCH /contradictions`; **`/ask` warnings**; `eval_contradictions`; `contradiction-draft`; synthetic smoke **non-B8** | **B1–B7 implemented; B8 calibration blocked on annotated data** |
| **F7** | Connectors | Local folder (v1); SharePoint/Microsoft Graph (v2) | **v1**; `connectors/` reserved |
| **F8** | Evaluation | `make eval`, baselines **B0/B1/B2/B3**, §13 metrics, **3 seeds + bootstrap 95%**, `eval_runs`; `eval_diff`, `eval_contradictions`, `eval_nli_backends`, `make eval-nli`, `make benchmark-draft`, `make contradiction-draft`; **no invented data** | Pipeline implemented; **`make eval*` blocked without annotated data** |

### NLI (shared, reusable)

`NLIClassifier` protocol (`llm/nli.py`) → `NLIResult(label, score, raw_label, nli_status)`. Backends: **`TransformersNLIClassifier`** (`MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`, multilingual XNLI, **CPU**, `model.eval()`, `no_grad`, `torch.manual_seed(0)`, seed 42; optional extra `.[nli]`); `OllamaNLIClassifier` (configured LLM, temp 0, robust JSON); `FakeNLI` (tests); `build_nli_classifier(backend=..., model=...)`; `nli_backend`, `nli_model`. **`nli_status=unavailable` when backend can't answer; never silent `neutral`.** Cache + `predict_batch`. `eval_nli_backends`. 

---

## Architecture

```mermaid
flowchart TD
    A[Connectors: folder / SharePoint] --> B[Ingestion: hash + snapshot + embeddings]
    B --> C[Parsing + chunking + version metadata]
    C --> D[(PostgreSQL 16 + pgvector)]
    D --> E[Temporal engine: as_of]
    E --> F[Semantic diff F4]
    E --> G[Contradiction candidates F6]
    G --> H[NLI multilingual]
    H --> I[Human review queue §7]
    E --> J[Answers with sources F3 + warnings]
    E --> S[Substitution F5]
    F --> K[FastAPI + Typer CLI]
    I --> K
    J --> K
    S --> K
```

`docker compose up`. **Layered**, async (FastAPI + asyncpg + SQLAlchemy 2 async), typed (`mypy --strict`), small functions. **No network beyond configured services.** **Prompt injection:** ingested documents are **data in explicit delimiters**, never instructions; LLM has **no tools**; LLM **cannot** override `nli_status`/grounding; **numeric grounding** verifies summary numbers against excerpts.

### State machines (§7)

**Version:** `agendada → vigente → substituida | revogada`. 
**Contradiction:** `candidata → descartada | pendente → confirmada | rejeitada → resolvida`; **invalid transition → error**; `confirmada → pendente` (reopen); `resolvida` when a version is no longer valid. 

### Temporal model (bitemporal)

- **Validity** (`valid_from`, `valid_to`): when a rule held in reality; filtered by `as_of`. 
- **Knowledge** (`ingested_at`): when the system learned the version. 
- Vigente in `d` iff `valid_from <= d AND (valid_to IS NULL OR d < valid_to)`. `status != 'revogada'`. `as_of` exclusive upper bound. 

> **`as_of` is implemented. `ingested_at` is stored. `known_at` query filtering ("what the system knew on a date") is NOT implemented in v0.1.0.** `PALIMPSESTO.md` lists it as target.

---

## Technology Stack

| Category | Technology |
|---|---|
| **Language** | Python 3.12 |
| **API** | FastAPI, Pydantic v2 + pydantic-settings |
| **CLI** | Typer + rich |
| **Database** | PostgreSQL 16 + **pgvector**; SQLAlchemy 2.0 async; **Alembic** (schema only via migrations `001`,`002`) |
| **DB driver** | asyncpg (app); psycopg2 (Alembic sync); greenlet |
| **Embeddings** | Ollama `bge-m3` (1024-dim, multilingual); `pgvector` cosine; graceful NULL fallback |
| **LLM** | Ollama (`qwen2.5`, temp 0; configurable); no vendor lock-in |
| **NLI** | multilingual XNLI `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` via **transformers + torch (CPU)**, optional `.[nli]`; Ollama alternative |
| **Numerics** | scipy (`linear_sum_assignment`), numpy |
| **Parsing** | pdfplumber, python-docx, Markdown, text |
| **Packaging** | hatchling; `src/` layout |
| **Testing** | pytest, pytest-asyncio, `@pytest.mark.integration`, respx, testcontainers (available) |
| **Quality** | **ruff**, **mypy strict**, pre-commit, GitHub Actions |
| **Container** | Docker, Docker Compose |
| **Evaluation** | custom reproducible pipeline; seed 42 / [42,43,44]; bootstrap 95% |

Only listed items are actually used. `SharePoint`/`Rust` are v2/v3 optional, not used. `pypdf` is installed but `pdfplumber` is used.

---

## Project Structure

```text
palimpsesto/
├── README.md                     # this document
├── PALIMPSESTO.md                # original project specification
├── AGENTS.md                     # coding-agent rules
├── CHANGELOG.md
├── LICENSE                       # MIT
├── Makefile                      # up, test, lint, eval, ...
├── Dockerfile
├── docker-compose.yml
├── docker-init.sql               # pgvector only; schema via Alembic
├── pyproject.toml
├── alembic.ini
├── .env.example
├── .pre-commit-config.yaml
├── alembic/
│   ├── env.py
│   └── versions/                 # 001_initial_schema, 002_contradictions_phase3
├── src/palimpsesto/
│   ├── __init__.py
│   ├── config.py                 # pydantic-settings (PALIMPSESTO_ prefix)
│   ├── api/                      # FastAPI app, routes, schemas
│   ├── cli/                      # Typer commands
│   ├── connectors/               # folder local v1 (SharePoint v2 reserved)
│   ├── ingest/                   # hash, snapshot, parsing, chunking, pipeline
│   ├── retrieval/                # temporal hybrid search
│   ├── temporal/                 # align, classify, summarize, analyzer (as_of, diff, supersedes)
│   ├── contradictions/           # candidates, detection, service, states
│   ├── llm/                      # OllamaClient, NLIClassifier + backends
│   └── db/                       # SQLAlchemy models, session
├── benchmark/
│   ├── data/                     # diff_gold, contradiction_gold.*, questions.*
│   ├── eval_diff.py
│   ├── eval_contradictions.py
│   ├── eval_nli_backends.py
│   ├── run_eval.py
│   ├── make_contradiction_draft.py
│   ├── make_benchmark_draft.py
│   └── annotation_guidelines.md
├── tests/                        # 290+ tests; @pytest.mark.integration
├── docs/
│   ├── index.html                # GitHub Pages
│   ├── report.md                 # honest report skeleton
│   └── limitations.md
├── examples/                     # synthetic §5 (férias v1/v2/v3 + Manual v4)
├── .github/workflows/            # ci.yml (CI); Pages branch build
└── data/                         # snapshots (gitignored)
```

---

## Requirements

**Mandatory**

- Python **3.12+** 
- **PostgreSQL 16** + **pgvector** (or `docker compose up db`) 
- **Docker + Compose** (recommended for full stack) 
- **Ollama** (local) + `ollama pull bge-m3` (embeddings); `ollama pull qwen2.5:0.5b` (optional LLM/NLI/resumo; app works with fallback) 
- **Network** only to configured services; `pip` to install 

**Optional**

- `.[nli]` → **transformers + torch (CPU)** for `TransformersNLIClassifier` 
- `.[dev]` → pytest, ruff, mypy, respx, testcontainers, aiosqlite, etc. 
- `greenlet` (`sqlalchemy[asyncio]`) + `aiosqlite` (tests) 
- Ollama LLM for `/ask` summarization; without it, `no_evidence`/excerpt fallback; `nli_status=unavailable` 

---

## Installation

```bash
git clone https://github.com/kill74/palimpsesto.git
cd palimpsesto
```

**Option A — full stack (recommended)**

```bash
make up                                  # Postgres + pgvector + Ollama + API (builds image)
# or:
docker compose up -d db ollama
docker compose up -d api

ollama pull bge-m3                       # embeddings
ollama pull qwen2.5:0.5b                 # optional LLM/NLI/resumo
```

**Option B — local development**

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"                  # + ".[nli]" for real NLI
docker compose up -d db ollama
make setup-db                            # alembic upgrade head  (or: make migrate)
ollama pull bge-m3
```

**Database schema is applied only via Alembic** (`alembic upgrade head`); `docker-init.sql` enables `pgvector` only. Migration `002_contradictions_phase3` adds **non-destructive nullable** contradiction columns.

**Verify:** `make test`, `make lint`, `make test-integration`, `palimpsesto health`, `curl localhost:8000/health`, API docs `http://localhost:8000/docs`.

---

## Configuration

**`Settings`** (pydantic-settings) reads `.env` + env; **prefix `PALIMPSESTO_`.** `.env.example` provided. **Never commit `.env` or secrets.**

| Variable | Default | Notes |
|---|---|---|
| `PALIMPSESTO_DATABASE_URL` | `postgresql+asyncpg://palimpsesto:palimpsesto_dev@localhost:5432/palimpsesto` | async app; Alembic converts to psycopg2. In compose, `@db`. |
| `PALIMPSESTO_OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama |
| `PALIMPSESTO_EMBEDDING_MODEL` | `bge-m3` | multilingual |
| `PALIMPSESTO_EMBEDDING_DIM` | `1024` | `vector(1024)` |
| `PALIMPSESTO_LLM_MODEL` | `qwen2.5:14b` | configurable; compose uses `qwen2.5:0.5b` |
| `PALIMPSESTO_LLM_TEMPERATURE` | `0.1` | `0.0` honored for deterministic calls (`if None`) |
| `PALIMPSESTO_LLM_MAX_TOKENS` | `1024` | |
| `PALIMPSESTO_NLI_BACKEND` | `transformers` | `transformers \| ollama \| fake` |
| `PALIMPSESTO_NLI_MODEL` | `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` | configurable by name |
| `PALIMPSESTO_RETRIEVAL_TOP_K` | `10` | |
| `PALIMPSESTO_RETRIEVAL_MIN_SCORE` | `0.3` | |
| `PALIMPSESTO_HYBRID_ALPHA` | `0.5` | 0=BM25, 1=vector; `0` preserved |
| `PALIMPSESTO_CONTRADICTION_THRESHOLD` | `0.7` | detection threshold; tuned on **dev** in eval |
| `PALIMPSESTO_DIFF_MIN_SIMILARITY` | `0.3` | section alignment |
| `PALIMPSESTO_DATA_DIR` | `./data` | snapshots |
| `PALIMPSESTO_LOG_LEVEL` | `INFO` | |

`nli_backend=ollama` uses configured `PALIMPSESTO_LLM_MODEL`. `nli_backend=fake` for tests/CI. **`nli_status=unavailable` if NLI can't answer.**

---

## Usage

### Ingest versioned documents (synthetic §5 example)

```bash
palimpsesto ingest ./examples/ferias_v1.md --doc "Regulamento de Férias" --valid-from 2023-01-01 --valid-to 2024-08-31
palimpsesto ingest ./examples/ferias_v2.md --doc "Regulamento de Férias" --valid-from 2024-09-01 --valid-to 2025-08-31
palimpsesto ingest ./examples/ferias_v3.md --doc "Regulamento de Férias" --valid-from 2025-09-01
palimpsesto ingest ./examples/manual_colaborador_v4.md --doc "Manual do Colaborador" --valid-from 2024-01-01 --version-no 4
# folder + overrides:
palimpsesto ingest ./docs/ --doc "Regulamento de Férias" --valid-from 2024-09-01 --source-uri <uri> [--valid-to <YYYY-MM-DD>]
```

### Ask / search / diff / contradictions / health

```bash
palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
palimpsesto ask "Qual é a política de teletrabalho?"          # no_evidence example
palimpsesto search "dias úteis" --as-of 2025-03-01 --top-k 10 [--min-score 0.3]
palimpsesto diff "Regulamento de Férias" --from 1 --to 2 [--verbose]
palimpsesto diff "Regulamento de Férias" --from 2 --to 3 --verbose
palimpsesto contradictions list --status pendente [--verbose]
palimpsesto contradictions confirm --id 1
palimpsesto contradictions reject --id 1
palimpsesto health
```

`--as-of` ISO `YYYY-MM-DD`. `--from`/`--to` version numbers. `no_evidence` on missing evidence.

---

## API Reference

FastAPI; docs `/docs`. Base `http://localhost:8000`. `PALIMPSESTO_`.

| Method | Route | Function |
|---|---|---|
| `GET` | `/health` | service + DB; `GET /` root |
| `POST` | `/documents` | create document `{title, source_uri?}` |
| `GET` | `/documents`, `/documents/{id}` | list / get; `skip`,`limit` |
| `POST` | `/documents/{id}/versions` | add version `{version_no, valid_from, valid_to?, file_path}` |
| `GET` | `/documents/{id}/versions`, `/documents/{id}/versions/{vid}` | list / get |
| `DELETE` | `/documents/{id}` | delete (cascade) |
| `GET` | `/search?q=&as_of=&top_k=&min_score=&hybrid_alpha=` | hybrid temporal search |
| `POST` | `/ask` | `{question, as_of?, confidence_threshold?}` → answer + sources + warnings |
| `GET` | `/diff?doc=&from=&to=` | semantic diff `from_version`/`to_version`; `POST /diff` |
| `GET` | `/supersedes/suggestions?document_id=&min_similarity=` | substitution candidates |
| `GET` | `/contradictions?status=&as_of=&skip=&limit=` | list |
| `GET` | `/contradictions/{id}` | get |
| `PATCH` | `/contradictions/{id}` | `{status, reviewed_by?}`; **invalid transition → 409** |
| `DELETE` | `/contradictions/{id}` | delete |

**`POST /ask` response:** `answer`, `as_of`, `confidence ∈ high\|low\|no_evidence`, `sources[]`, `warnings[]`, `metadata`. `no_evidence` + no sources on no evidence; `possible_contradiction` warnings. **`/diff`** `ChangeResponse[]`: `change_type`, `section_a/b`, `similarity`, `nli_ab`, `nli_ba`, `nli_score`, `nli_score_ab`, `nli_score_ba`, `nli_available`, `nli_status`, `summary`, `excerpt_before/after`, `alignment_mode`, `is_metadata` + `summary` + `alignment_mode`. 

---

## CLI Reference

`palimpsesto` (Typer). Commands verified.

```text
palimpsesto ingest <path> --doc <title> --valid-from <YYYY-MM-DD> [--valid-to] [--source-uri] [--version-no]
palimpsesto ask <question> [--as-of <YYYY-MM-DD>]
palimpsesto search <query> [--as-of] [--top-k] [--min-score]
palimpsesto diff <doc-title> --from <n> --to <n> [--verbose]
palimpsesto contradictions {list,confirm,reject} [--id] [--status] [--verbose]
palimpsesto health
```

---

## Data Model

PostgreSQL; **schema only via Alembic**. Portuguese full-text `tsvector` + trigger; `pgvector` `vector(1024)`; `version_status`/`contradiction_status` enums (`values_callable`).

```text
documents(id, title, source_uri, created_at, updated_at)
document_versions(id, document_id→documents, version_no, content_hash,
    valid_from, valid_to, ingested_at, supersedes_id→document_versions, status, raw_path)
chunks(id, version_id→document_versions, section, position, page, text, embedding vector(1024), tsv tsvector)
contradictions(id, chunk_a→chunks, chunk_b→chunks, nli_score, nli_label, status,
    reviewed_by, reviewed_at, created_at, updated_at,
    nli_status, mode, nli_score_ab, nli_score_ba, as_of, signals JSONB)   -- 002 additive
eval_runs(id, config_json, metrics_json, git_sha, created_at)
alembic_version
```

`version_status ∈ {agendada, vigente, substituida, revogada}`; `contradiction_status ∈ {candidata, pendente, confirmada, rejeitada, descartada, resolvida}`. 

```mermaid
erDiagram
    documents ||--o{ document_versions : has
    document_versions ||--o{ chunks : has
    document_versions }o--o| document_versions : supersedes
    chunks ||--o{ contradictions : chunk_a
    chunks ||--o{ contradictions : chunk_b
```

---

## Security

**No authentication/authorization is implemented in v0.1.0** (single-tenant, local/private; §4 per-user perms v2). Do not expose `/docs`/API publicly without adding auth; restrict network. `CORS=*` by default (configure for production). 

- **Privacy:** local models; **no calls beyond configured services** (PostgreSQL, Ollama, HF cache); no telemetry. 
- **Prompt injection:** documents are **data in `<<<...>>>`**, never instructions; LLM **no tools**; **numeric grounding**; `nli_status=unavailable` not spoofable. 
- **Secrets:** never commit `.env`/keys; `.env.example`; `PALIMPSESTO_*`; no hardcoded credentials in source; `POSTGRES_PASSWORD`. `.gitignore`. 
- **Schema safety:** Alembic; **non-destructive `002`**; `valid_to>valid_from`. 
- **Robustness:** `raise_server_exceptions` handling; `nli_status`; `no_evidence`. 

No claims of compliance certification; not production-grade. 

---

## Evaluation and Honesty

Reproducible; seed **42** / **[42,43,44]**; **no invented benchmark data.** `make test` doesn't prove accuracy; **evaluation needs annotated gold.** 

- `make eval-diff` (`diff_gold.yaml`, P/R/F1 + alignment; `N/A` not `0.0`; `--nli real|fake`). 
- `make eval-contradictions` (`contradiction_gold.yaml`, **≥40** annotated; dev/test; threshold F1-dev→test; **not tuned on test**; `nli_only/rules_only/hybrid`; per-model; **bootstrap 95%**; accuracy-per-label; **not synthetic-as-real**; `nli_status` never 0). 
- `make eval-nli` (`eval_nli_backends.py`, transformers vs Ollama, acordo + kappa + time; deterministic). 
- `make eval` (Fase 4 `run_eval.py`, `questions.yaml`, B0–B3 §13, **3 seeds + bootstrap**, `eval_runs`, **accuracy not fabricated**). 

**`make contradiction-draft`, `make contradiction-synthetic-smoke`, `make benchmark-draft`.** `contradiction_gold.synthetic.yaml` **synthetic smoke NOT B8**. `docs/report.md`, `docs/limitations.md`, `benchmark/annotation_guidelines.md`. 

**Hard rule: "Do not invent evaluation data."** Without real annotated gold, only smoke/draft + `blocked` output. **B8 calibration requires annotated `contradiction_gold.yaml` (≥40); Phase-4 `make eval` requires annotated `questions.yaml`.** 

---

## Testing

```bash
make test              # pytest (unit + hermetic API; no real DB/Ollama needed)
make test-unit         # -m "not integration"
make test-integration  # docker compose real db+ollama+api, no mocks
make test-cov          # coverage
make typecheck         # mypy --strict
```

**`290+` tests**; `tests/`; `@pytest.mark.integration`. Hermetic `get_db` override; `FakeNLI`; `AsyncMock`; no real Ollama for unit. CI `pytest`. **mypy strict + ruff clean.** `make test` (no coverage) is the gate. **`make test-cov`: measured ~68% line coverage; `fail_under=65`; no claim of 100%/80%.** Verify `make test-cov`. 

---

## Development

```bash
make install format lint typecheck
make migrate migrate-down migrate-revision msg="..."   # Alembic only
make seed
make pre-commit
```

- **Conventions:** simple typed code (`mypy --strict` src/), small functions, `ruff`, **conventional commits**, feature branch (not `main`). 
- **Schema changes only via Alembic migration** + ask. `make lint` = ruff + mypy. 
- `make eval*`, `make contradiction-*`, `make benchmark-draft`. 

---

## Deployment

```bash
docker compose up -d                 # db + ollama + api
alembic upgrade head                 # (host) or container start; schema via Alembic
uvicorn palimpsesto.api.main:app --host 0.0.0.0 --port 8000
```

`Dockerfile` `pip install -e .[dev]`, `COPY README/LICENSE/src/tests`, `uvicorn`. `docker-compose` `PALIMPSESTO_*`; `db` health; `ollama`; `POSTGRES_PASSWORD`. **CI `docker build` + tests-in-Docker.** **GitHub Pages** `docs/index.html` (`main`/`docs` build) `https://kill74.github.io/palimpsesto/`. 

**Production considerations (not shipped):** add auth; `CORS`; secrets manager; `local_files_only` NLI offline; DB backups; structured logging; rate limits; `qwen` model + `bge-m3` provisioning; **`nli_status` monitoring**; `PALIMPSESTO_*`. **No HA/observability/TLS bundled.** Not production-grade. 

---

## Performance and Scalability

- Hybrid retrieval: BM25 `GIN` + `pgvector` `ivfflat` + **`linear_sum_assignment`** (not all-pairs; contradiction candidate filtering avoids quadratic). 
- Async SQLAlchemy pool; `predict_batch`; **NLI cache `(sha256,sha256,model)`**. 
- **No measured benchmarks in repo;** `make eval` `latency p50/p95` when run; no invented numbers. 
- `n_pairs_evaluated`/`n_pairs_cached`. Candidate `max_pairs`. 

---

## Limitations and Known Issues

See `docs/limitations.md`. 

- **`as_of` implemented; `known_at`/`--known-at` filtering NOT implemented in v0.1.0** (`ingested_at` stored). 
- **Alignment 1↔1; split/merge 1→N, N→1 not tracked.** 
- **regex numeric vs semantic not total; `nli_status=unavailable` conservative; NLI measured not guaranteed; grounding numeric necessary-not-sufficient; `summary=None` fallback; `accuracy` not fabricated; `N/A`.** 
- **`alignment_mode=positional` when no embeddings; `similarity` not a type guarantee.** 
- **`section` renamed→add+remove; `section=None`; metadata noise.** 
- **No auth; CORS*; no OCR; `connectors/` SharePoint v2; `nli_score` raw.** 
- **B8 / Phase-4 calibration blocked without annotated data; not production.** `hybrid` threshold not tuned absent gold. 
- `summary` noise; `_generate_summary` content-only. 

---

## Roadmap

See `PALIMPSESTO.md` §15 + `CHANGELOG.md`. 

- **Completed:** F1; F2/2.5; F3 B1–B7; F4 pipeline; F5; mypy/ruff; Docker; CI; Pages; v0.1.0. 
- **In progress:** F7 SharePoint; `known_at`; F3 B8 calibration harness ready. 
- **Planned / requires data:** **B8** `contradiction_gold.yaml`≥40; Fase4 `questions.yaml`; `make eval` real; N↔M split/merge; `mDeBERTa` offline tuning. 
- **Under consideration:** SharePoint; Rust `PyO3` diff; per-user perms; `known_at`. 

---

## Contributing

Contributions welcome. 

1. Branch from `main`; **never commit directly to `main`**; conventional commits. 
2. `pip install -e ".[dev,nli]"`; `make test && make lint && make test-integration`. 
3. **Schema changes only via Alembic migration + discuss first.** 
4. **Do not invent evaluation data**; mark `synthetic`. 
5. PR; `make test`,`make lint`; `docs/limitations.md`. 

---

## License

[MIT](./LICENSE) © Palimpsesto. 

---

## Acknowledgements and References

Python, FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL, pgvector, asyncpg, Typer, rich, scipy, numpy, pdfplumber, python-docx, Ollama, Hugging Face **transformers**, **mDeBERTa-v3 / XNLI** (`MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`), `bge-m3`, **scipy `linear_sum_assignment`**, `pytest`, `ruff`, `mypy`. 

Original specification `PALIMPSESTO.md`. Research context: RQ1–RQ3, baselines B0–B3, §13. PT-PT. `Palimpsesto` original project name. GitHub `kill74/palimpsesto`. 

---

## Quick smoke (fresh)

```bash
make up && ollama pull bge-m3 && make migrate
palimpsesto ingest ./examples/ferias_v1.md --doc "Regulamento de Férias" --valid-from 2023-01-01
palimpsesto ingest ./examples/ferias_v2.md --doc "Regulamento de Férias" --valid-from 2024-09-01
palimpsesto ask "Quantos dias de férias?" --as-of 2025-03-01
palimpsesto diff "Regulamento de Férias" --from 1 --to 2 --verbose
make test && make lint && make test-integration && make eval-diff
```

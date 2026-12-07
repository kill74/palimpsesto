# Senior scan report (Phase B)

> Baseline SHA: **`e428131f8b666251a6b2b468119657ef88096eb9`** (2026-12-07, before this branch).
> Environment: Linux x86_64, 12 CPUs, 14 GiB RAM, Python 3.15.2 (local) / 3.12.16 (CI parity),
> PostgreSQL 16.16, pgvector 0.8.7, Ollama (qwen2.5:7b / 0.5b, bge-m3).
> Honest rule: "no findings here" means **none found by these methods**, never "proven absent".

## S0 — Baseline
- Full gate green at the baseline (see RUN_LOG): 722 unit, 24 integration + 2 skipped, mypy strict (51 files), ruff, bandit, pip-audit, secret scan, docs-check, `alembic check`.
- Coverage baseline: line **88%**, branch **85%** (gate 85). Bench baseline: `docs/perf/bench.md` (align 11.4 ms, numbers 47.8 ms, `change_kind` 293.9 ms, tsquery 0.06 ms).

## S1 / S6 — Tools run (summarized, triaged)
| Tool | Result |
|---|---|
| `ruff --select B,S,C4,PERF,SIM,RET,ASYNC,TRY,RUF,DTZ,PIE,G,LOG,PLE,PLW,ARG src/ scripts/` | 269 hits, mostly rules the project intentionally ignores (TRY003 114, B008 29, S311 17, RUF100 17). Meaningful codes fixed: B904, ASYNC240, PLW2901, S101, RUF059, RUF021. **Decision: do NOT permanently enable this extended set** (noise outweighs signal; `DECISIONS.md`). |
| `bandit -r src/ -l` (incl. Low) | 2 Low B311 (`random` for retry jitter, non-crypto) — accepted, not security. |
| `vulture src/` | 0 dead code. |
| `pip-audit --skip-editable` | 0 known vulnerabilities. |
| `deptry src tests scripts` | undeclared direct imports (`numpy`, `rich`, `yaml`) + 3 unused deps → fixed; now 0. |
| `pip-licenses` (181 pkgs) | MIT/Apache/BSD dominant; MPL-2.0 (tqdm, dev), LGPL libquadmath bundled inside the scipy wheel, NVIDIA proprietary CUDA libs pulled only by the optional `[nli]` torch extra. Recorded; no distribution claim. |
| `trivy image` / `trivy config` / SBOM | In CI (container scan + SBOM) — green; manifests 0 HIGH/CRITICAL. |
| `python -X dev -W error -m pytest` | Existing RuntimeWarnings come from mocked pipeline tests (pre-existing, documented); not introduced here. |
| `gitleaks` (full history) | Binary unavailable; equivalent pattern scan over tracked files (`scripts/check_secrets.py`) is clean. History-wide scan is **NOT VERIFIED** here (needs gitleaks). |

## S2/S3/S4/S5 — Findings ledger

| id | sev | category | location | evidence | fix | status |
|---|---|---|---|---|---|---|
| F1 | S2 | robustness | `api/routes/{diff,supersedes,contradictions}.py`, `cli/main.py` | ruff B904 | `raise ... from exc` / `from None` | fixed |
| F2 | S2 | async | `api/routes/documents.py`, `cli/main.py` | ruff ASYNC240 | blocking path work moved to `asyncio.to_thread` / before the loop | fixed |
| F3 | S2 | robustness | `scripts/data/build_questions.py`, `client.py` | ruff S101 | asserts that vanish under `-O` replaced by explicit `RuntimeError` | fixed |
| F4 | S3 | quality | `scripts/gen_module_map.py`, `eval_external_nli.py`, `annotate.py` | ruff PLW2901/RUF059/RUF021 | rename / unused var / parentheses | fixed |
| F5 | S1 | concurrency (TOCTOU) | `ingest/pipeline.py::_get_or_create_document` | 6 parallel ingests → `UniqueViolation` wrapped as generic error | SAVEPOINT + re-select the winner | fixed + `tests/test_concurrency.py` |
| F6 | S1 | correctness | `ingest/pipeline.py::ingest_document` | retryable `VersionConflictError` was re-wrapped into `IngestionError` | re-raise it unchanged | fixed |
| F7 | S2 | resource growth | `connectors/sharepoint.py` sync state | `item_keys` grew forever | prune deleted items (`remove_item_key`) | fixed + test |
| F8 | S3 | typing | `ingest/ocr.py` | `render_page: object` + ignore | `Callable[[int], bytes]` | fixed |
| F9 | S2 | performance | `temporal/classify.py::_entity_tokens` | profile: 0.179 s of 0.479 s | single regex pass | fixed: `change_kind` 1 MB **293.9 → 212.4 ms** (IQR 3.5 ms) |

### Dynamic verification (S3)
- **Soak** (24 s, uvicorn + async load on `/health,/ready,/documents,/contradictions,/metrics,/search`): **14 808 requests**, zero 5xx, RSS **+1.7 MB**, open FDs **+1** → no leak beyond tolerance. `asyncio` task count not sampled externally (documented gap).
- **Fault injection** (stop Postgres mid-run): `/ready` → **503 not_ready**, `/health` → **200 unhealthy** (liveness preserved), process alive; after restart `/ready` → **200** and `/health` healthy. No crash, no restart needed.
- **Concurrency stress**: 6 parallel ingests → outcomes `{ok, conflict}` only, **1 current belief**, **0 overlapping current valid intervals**.

### Performance (S5)
- Profile-driven only: `_entity_tokens` was 37% of `change_kind`; after the change `change_kind` 1 MB is 212.4 ms (28% faster). Numbers in `docs/perf/bench.md`. pgvector/KNN tuning was **not** attempted (no production dataset; not measurable here).

## Unfixed / justified
- `starlette` imported directly but provided by FastAPI (documented deptry ignore; do not pin separately).
- B311 `random` for jitter (not cryptographic).
- `tsv`/index objects are migration-owned (excluded from autogenerate, documented in `alembic/env.py`).
- Branch coverage 85% (< 90% target) and **mutation testing PARKED** (mutmut rejects the environment).

## What this scan did not cover
- A live OTLP backend, a real Kubernetes cluster, production-scale datasets/load, gitleaks history scan, mutation score, and any human-only B8 work.

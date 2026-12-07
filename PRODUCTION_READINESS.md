# Production Readiness & Engineering Hardening — Palimpsesto

**Final verdict (honest): `NOT PRODUCTION READY`.** Not a claim of `PRODUCTION READY`. Not every gate can be verified. No fabricated checks. **No security regression introduced. No data discarded. No suppressed errors.**

## Executive Summary

Strong senior-grade **v0.1.0** baseline. This audit adds **safe, minimal hardening + scans**, but **does not** implement RBAC/tenant isolation, `known_at`, N↔M, or invent eval data. **Added after this audit:** optional API-key auth (`PALIMPSESTO_REQUIRE_AUTH`, default off) + production config validation; hardened `Dockerfile` (multi-stage, non-root, healthcheck).

**Baseline verified:** `make test` (298+) `make test-integration` `make test-cov` ~68 `make lint` `mypy strict` `ruff` `pip-audit` `bandit`. 

## Hardening applied (this pass)

- **Bandit (`bandit -r src/ -ll`, `B101`/`B615`/`B608`)**: **`version_clause IN`→`= ANY(:version_ids)`** bound array (not f-string); `Medium:0`,`High:0`. 
- **Bandit (`bandit -r src/ -ll`, `B101`/`B615`)**: `assert→raise` (nli + NLIClassifier); **`from_pretrained` `revision` pinning + `local_files_only`**. **0 Medium+ severity.**
- **`pip-audit` gating + `bandit` CI, no `||true`.** 
- **`/docs` `/redoc` `/openapi.json` disabled in `PALIMPSESTO_ENVIRONMENT=production`.** 
- **`.dockerignore`.** 

**Previously hardened:** path traversal (allowed-root), **tsquery sanitization**, **bounded NLI caches**, `or→if None`, `_update_version_status` auto `valid_to`+`supersedes`, `PALIMPSESTO_CORS_ORIGINS`, `nli_status=unavailable`, no-evidence, prompt-injection, `mypy strict`. 

## Security

**Discovered+fixed:** CRITICAL path traversal; HIGH tsquery; `B101`; `B615`. **Remaining (BLOCKERS for production):** **auth = API-key optional only** (`require_auth=false` default; no RBAC, no tenant isolation), `CORS` default `*`, no TLS, no rate limits, no secrets manager, no CSRF, `pip-audit` `palimpsesto` skip, no container scan, no secret scanning. **SAST `bandit -ll` gated in CI (no `||true`).** **No production claim.**

## Data Integrity / Temporal

- `valid_from/valid_to`, `as_of`, `supersedes`, `content_hash`, `version_no`, `ingested_at`. **auto-close `valid_to`.** 
- **`known_at` NOT implemented.** 
- **1↔1; split/merge NOT.** 
- **`nli_status`; `no_evidence`; `N/A`; not fabricated.** 

## Contradiction evaluation / NLI calibration

**B8 NOT complete.** `nli_score` **not calibrated probability** unless measured. **NOT claim P/R/F1.** 

**BLOCKED:** `contradiction_gold.yaml` **≥40 manually verified**; `make eval-contradictions`. 
**Fase4 BLOCKED:** `questions.yaml` (10–20 docs + 100–200 Q PT-PT §12 + 2nd annotator + concordance); `make eval`. **No invented data.** `make contradiction-draft`, `make benchmark-draft`, `make contradiction-synthetic-smoke` (NOT B8). 

## Database

- PostgreSQL + pgvector; **Alembic only**; `001`,`002`. no prod manual. 
- `ON DELETE CASCADE`, `CHECK`, `UNIQUE`, enums. `pgvector` `ivfflat` + `GIN`. `pool_pre_ping`. 
- **Backups + PITR + restore test NOT verified.** `pool` sizing. `known_at`... 

## Reliability

- async; `db.close`; `httpx`; context; `mypy`. `nli`... 
- `_nli_cache` **bounded**; **timeouts httpx**; `no_evidence`; `nli_status`. 
- **NOT** rate-limit, circuit-breaker (half-open), retry+jitter for all transient, k8s, HA, graceful drain proven, full cancellation proof, **runtime leak profiling NOT performed.** 

## Observability

`/health`,`/ready`,`/health` DB; `nli_status`. **NOT** structured JSON, `/metrics`, OTel tracing, alerting, `eval_runs`. 

## Testing

`make test`,`test-unit`,`test-integration`,`test-cov`,`lint`,`pip-audit`,`bandit`. **NOT** 90% cov, fuzz, concurrency full, memory profiling, full CI prod run. **Coverage ~68%.** 

## Deployment / Privacy

Docker + compose + `Dockerfile` + `.dockerignore`. **`docs` off prod.** local-first, no telemetry. `PALIMPSESTO_*`. **NOT** k8s, HA, backup/restore proof, `local_files_only` default, RPO/RTO, rolling/rollback prod. **No GDPR compliance claim.** 

## NOT DONE (mandatory gates not passed)

**Cannot `PRODUCTION READY`.** 

---

## Remaining + what's needed (prioritized)

1. **AUTH + RBAC + tenant isolation** (API-key **done** — optional, default off; **remaining: OIDC/JWT + per-user scope; schema `owner_id`/`tenant_id` + ask**). 
2. ~~`pip-audit`/`bandit` + pin + `local_files_only`; no `||true`~~ **DONE**; **remaining: container scan.** 
3. **`contradiction_gold.yaml` + `questions.yaml` + `make eval*`.** 
4. **`known_at`.** 
5. **backups + PITR restore test + RPO/RTO.** 
6. **observability (structured logs, metrics, OTel, alerts).** 
7. **rate limits + circuit breaker + retry + timeouts.** 
8. **k8s/HA + rolling + rollback**; ~~prod config validation~~ **DONE** (`validate_production_config` fail-fast at startup). 
9. **90% cov + concurrency + fuzz + leak profiling.** 
10. **`_diff_sections` batching + N+1 + `_nli_cache`.** 
11. **GDPR retention.** 
12. ~~production hardening `Dockerfile`~~ **DONE** (multi-stage, non-root uid 1000, healthcheck; base tag pinned — not digest; resource limits pending in compose/k8s). 

**NOT claim production. NOT claim leak-free. NOT claim secure-complete.**

## Gate status (generated)

> Gerado por `scripts/readiness.py --write`. Não editar à mão.

Contagens: PASS 8 · FAIL 1 · NOT_VERIFIED 11.

| gate | status | kind | detail |
|---|---|---|---|
| lint | **PASS** | automated | All checks passed! |
| typecheck | **PASS** | automated | Success: no issues found in 51 source files |
| unit_tests | **PASS** | automated | ================ 722 passed, 26 deselected, 4 warnings in 4.61s ================ |
| integration_tests | **PASS** | automated_env | ================ 24 passed, 2 skipped, 722 deselected in 2.70s ================= |
| bandit | **PASS** | automated |  |
| pip_audit | **PASS** | automated | palimpsesto distribution marked as editable |
| secret_scan | **PASS** | automated | secret scan: clean |
| docs | **FAIL** | automated |  \| `src/palimpsesto/contradictions/detection.py` \| Contradiction detection with three configurable modes (RQ2 ablation |
| b8_refusal | **PASS** | automated | } |
| restore_drill | **NOT_VERIFIED** | automated_env | running Postgres + a seeded source DB; run `make restore-drill` |
| b8_annotations | **NOT_VERIFIED** | human | 40 human annotations: make annotate-sample && make annotate-contradictions ANNOTATOR=<id> |
| second_reviewer | **NOT_VERIFIED** | human | a second human reviewer (PROFILE=reviewer2) for kappa |
| question_review | **NOT_VERIFIED** | human | rewrite/verify the 150 constructed questions (149 LLM-flagged) |
| licences | **NOT_VERIFIED** | human | confirm docs/QUESTIONS.md Q13-Q17 (DRE, ASSIN, PORTULAN, section 12 spec, EUR-Lex) |
| oidc_idp | **NOT_VERIFIED** | external | real IdP issuer/audience/JWKS + client credentials |
| prod_db_role | **NOT_VERIFIED** | external | production PostgreSQL non-superuser role + PALIMPSESTO_REQUIRE_RLS=true |
| tls_domain | **NOT_VERIFIED** | external | TLS certificates + domain + reverse proxy/ingress |
| prod_restore | **NOT_VERIFIED** | external | production/staging restore drill + RPO/RTO definitions |
| sharepoint | **NOT_VERIFIED** | external | SharePoint/Graph credentials + confirm the delta-sync assumption |
| gdpr | **NOT_VERIFIED** | human | GDPR/DPIA retention and legal decisions |

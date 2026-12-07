# Readiness matrix (STEP A)

> Gerado de `READINESS_MATRIX.yaml` por `scripts/gen_readiness_matrix.py`. **Não editar à mão.** Status: DONE · PARTIAL · NOT_STARTED · HUMAN_BLOCKED · EXTERNAL.
> **B8 / Fase 4: HUMAN-BLOCKED.** Silver é LLM-anotado, nunca gold nem human-verified.

## Briefs disponíveis

- **HARDENING:** summary only (docs/hardening/REPORT.md); WP3-WP11 brief text not in repo
- **LIMITATIONS_CLOSURE:** brief text not in repo; audited via docs/LIMITATIONS.md + docs/limitations.yaml
- **DATA_ACQUISITION:** delivered this session (docs/hardening/REPORT.md 12-19)
- **LLM_SILVER:** delivered this session (docs/hardening/REPORT.md 20)

## Contagem por estado

| estado | n |
|---|---|
| DONE | 28 |
| PARTIAL | 7 |
| NOT_STARTED | 2 |
| HUMAN_BLOCKED | 8 |
| EXTERNAL | 5 |

**Total: 50 linhas.**

## Matriz

| brief | id | item | estado | evidência | input necessário |
|---|---|---|---|---|---|
| HARDENING | WP1 | auth (none\|api_key\|oidc), RBAC, multi-tenant | **DONE** | pytest tests/test_auth_oidc.py (24), test_rbac.py (15), test_authz_matrix.py (68), test_tenant_scoping.py (10), test_rls.py (9) all pass | — |
| HARDENING | WP1-H | OIDC against a real IdP | **EXTERNAL** | mocked JWKS (respx) only; REPORT §6 | IdP issuer/audience/JWKS URL + client credentials |
| HARDENING | WP1-F1..F5 | RLS fail-closed, separated roles, py3.12/13, bandit B110, coverage note | **DONE** | REPORT §9; migrations 004_rls; tests/test_rls_integration.py green in `pytest -m integration` (11 passed, 2 skipped) | — |
| HARDENING | WP1-PROD | production non-superuser DB role + RLS proof | **HUMAN_BLOCKED** | REPORT §4.1, §6 | production PostgreSQL role (NOSUPERUSER NOBYPASSRLS) + PALIMPSESTO_REQUIRE_RLS=true |
| HARDENING | WP2.1 | CORS allowlist + prod fail-fast | **DONE** | pytest tests/test_cors.py | — |
| HARDENING | WP2.2 | rate limiting | **DONE** | pytest tests/test_rate_limit.py (12, incl. real Redis in CI); PR #20 | — |
| HARDENING | WP2.7 | pip-audit gate | **DONE** | pip-audit --skip-editable => no known vulnerabilities | — |
| HARDENING | WP-docs | full documentation + docs gate | **DONE** | make docs-check (interrogate 100%, mkdocs --strict, drift) passes | — |
| HARDENING | WP3-WP8 | other hardening packages | **EXTERNAL** | no record in REPORT.md | the HARDENING brief text (WP3-WP8) to enumerate items |
| HARDENING | WP9 | backup + restore drill | **NOT_STARTED** | docs/ops/runbook-pointers.md has pointers only | implement scripts + run local drill (package 2); production drill HUMAN_BLOCKED |
| HARDENING | WP10-WP11 | remaining hardening packages | **EXTERNAL** | no record | brief text |
| HARDENING | HUMAN-GDPR | GDPR/DPIA/retention legal decisions | **HUMAN_BLOCKED** | REPORT §7 | data-protection decisions + retention policy |
| LIMITATIONS_CLOSURE | LC* | LC0-LC11 brief items | **EXTERNAL** | brief text not in repo | PALIMPSESTO_LIMITATIONS_CLOSURE.md |
| LIMITATIONS_CLOSURE | known_at | bitemporal known_at | **NOT_STARTED** | docs/LIMITATIONS.md | implement (package 3) |
| LIMITATIONS_CLOSURE | N-M | N<->M alignment + rename | **DONE** | align.py match_kind split/merge + rename, group_id; pytest tests/test_align.py (24) | — |
| LIMITATIONS_CLOSURE | normalization | normalization + non-null section ids | **DONE** | align.py _normalize_text (NFC+ws) + Section.section_id always set; pytest tests/test_align.py | — |
| LIMITATIONS_CLOSURE | numeric | numeric module (reject-only grounding, ReDoS-safe) | **DONE** | summarize.verify_summary_grounded rejects ungrounded; adversarial timing test tests/test_classify.py passes | — |
| LIMITATIONS_CLOSURE | embeddings | embedding fallback chain + change_kind | **PARTIAL** | mean embedding fallback in align.py | full chain + semantic-risk change_kind (package 3) |
| LIMITATIONS_CLOSURE | nli_failsafe | NLI fail-safe (unverified, never no-contradiction) | **DONE** | eval_contradictions excludes unavailable pairs (None metrics, unverified_rate); pytest tests/test_eval_contradictions.py | — |
| LIMITATIONS_CLOSURE | ocr | OCR opt-in extra | **PARTIAL** | ingest/ocr.py + [ocr] extra + Dockerfile.ocr; pytest tests/test_ocr.py (7) with fake engine; real OCR NOT VERIFIED (no tesseract); chunk text_source persistence not wired | tesseract/poppler to verify accuracy; wire text_source/ocr_confidence into chunks |
| LIMITATIONS_CLOSURE | sharepoint_v2 | SharePoint v2 Graph delta sync | **PARTIAL** | connectors/{graph,sharepoint}.py + migration 008 sync-state (RLS); pytest tests/test_sharepoint_graph.py (11: pagination, 429, idempotency, deletions, malformed, SSRF, versions, mapping, DbSyncState); not wired into ingest CLI/API | wire into ingestion; confirm Graph assumption; live -m live contract test |
| LIMITATIONS_CLOSURE | L8 | human-verified contradiction gold (B8) | **HUMAN_BLOCKED** | 0/40; make eval-contradictions blocked | 40 human annotations via make annotate-sample/annotate-contradictions |
| LIMITATIONS_CLOSURE | L9 | human benchmark questions + 2nd annotator | **HUMAN_BLOCKED** | questions.yaml absent; 149/150 LLM-flagged | human rewrite/verification of 150 questions + 2nd reviewer |
| DATA_ACQUISITION | DA0 | legal pre-flight + manifest validator + polite client | **DONE** | pytest tests/test_data_fetch.py (22); docs/data/SOURCES.md | — |
| DATA_ACQUISITION | DA1 | fetchers + real corpus + PII gate + normal-path ingestion | **DONE** | 14 docs/90 versions ingested; make data-fetch => 90 verified, 0 drift | — |
| DATA_ACQUISITION | DA2 | independent miner + 160 stratified candidates | **DONE** | pytest tests/test_miner.py (13); 160 auto_proposed | — |
| DATA_ACQUISITION | DA3 | constructed temporal QA (150) | **DONE** | pytest tests/test_constructed_questions.py; 150 items spans verified | — |
| DATA_ACQUISITION | DA3-H | human spot-check of constructed questions | **HUMAN_BLOCKED** | 149/150 LLM-flagged | human review before questions.yaml |
| DATA_ACQUISITION | DA4 | external NLI validation on licensed dataset | **EXTERNAL** | ASSIN licence unknown -> refused; synthetic stand-in only | a human-labelled Portuguese NLI dataset with a verifiable open licence |
| DATA_ACQUISITION | DA5 | human annotation CLI | **DONE** | pytest tests/test_annotate.py (9); make annotate-contradictions | — |
| DATA_ACQUISITION | DA5-H | the human review itself | **HUMAN_BLOCKED** | 0 reviews | ANNOTATOR=<human id> |
| DATA_ACQUISITION | DA6 | datasheet/results/limitations/CI | **DONE** | docs/data/DATASHEET.md, docs/eval/RESULTS.md, docs/limitations.yaml, CI data-gates | — |
| LLM_SILVER | LS1 | annotator ensemble + manifest + cache | **DONE** | real run qwen2.5:7b@845dbda0ea48; 675 calls; data/silver/annotator_manifest.json | — |
| LLM_SILVER | LS1-IND | model-independent annotators | **PARTIAL** | only one generative model installed (qwen2.5:7b); 2 prompt configs + k=3, declared NOT model-independent | a second LLM family in Ollama for a truly independent annotator |
| LLM_SILVER | LS2 | strict aggregation (+ majority sensitivity) | **DONE** | pytest tests/test_silver.py; 54 llm_silver / 106 needs_human | — |
| LLM_SILVER | LS3 | known-truth controls + pre-committed gate | **DONE** | gate 0.75 committed before run; PA 0.7559, PB 0.8346 => passed | — |
| LLM_SILVER | LS4 | silver system eval + constructed eval | **DONE** | eval_runs persisted; silver P/R/F1 null (no positives); constructed answer_in_context 0.9248 [0.8797,0.9624] | — |
| LLM_SILVER | LS5 | PT-PT question review (LLM flags) | **DONE** | 150 reviewed, 149 flagged; suggestions not applied | — |
| LLM_SILVER | LS6 | blind human sample prepared | **DONE** | 40-item blind sample; docs/eval/HUMAN_VALIDATION.md | — |
| LLM_SILVER | LS6-H | human review of the sample | **HUMAN_BLOCKED** | 0 done | a human reviewer (+ optional second for kappa) |
| LLM_SILVER | LS7 | licence questions conservative defaults | **DONE** | docs/QUESTIONS.md Q13-Q17 | — |
| LLM_SILVER | LS7-H | licence confirmations | **HUMAN_BLOCKED** | decisions pending | maintainer/licensor answers |
| LLM_SILVER | LS8 | docs, wording, forbidden-wording test | **DONE** | pytest tests/test_forbidden_wording.py; docs/data/DATASHEET.md | — |
| LLM_SILVER | LS-DELIVERY | PR/CI/merge per §12 | **DONE** | PRs #16-#28 merged; main re-verified | — |
| HARDENING | READY-1 | circuit breaker (half-open) + graceful shutdown + cancellation tests | **DONE** | PR #29; pytest tests/test_llm.py (26 incl. breaker states + cancellation), tests/test_api.py (lifespan close) | — |
| HARDENING | READY-1B | retention/erasure/export + audit log | **DONE** | migration 007 audit_log (append-only, RLS); data_lifecycle.py export/erase/retention; admin API + CLI; pytest tests/test_data_lifecycle.py (7) + test_admin_data.py (6) | — |
| HARDENING | READY-2 | backup scripts + PITR + automated local restore drill | **PARTIAL** | scripts/ops/backup_restore.py + nightly-drill.yml + deploy/postgres PITR config; local drill passed (migrations/rows/hash/RLS). Prod drill pending | production restore drill + RPO/RTO (human/infra) |
| HARDENING | READY-4 | compose hardening + k8s manifests | **PARTIAL** | compose hardened (caps, read-only, limits, healthcheck, secrets); k8s manifests kubeconform 12/12 + trivy config 0; kind deploy NOT VERIFIED (no kind) | a cluster (kind) to verify rolling update/rollback; registry image |
| HARDENING | READY-5 | branch coverage >=90, mutation testing, fuzz, concurrency, bench | **PARTIAL** | line 88% (gate 85), branch 85%, hypothesis properties, 0/20 flaky runs, make bench measured; mutation testing PARKED (mutmut config rejects env: mutants overlaps /); branch 90% not reached | fix mutmut runner config in a scoped worktree |
| HARDENING | READY-7 | readiness.py + gates.yaml | **DONE** | scripts/readiness.py + gates.yaml (20 gates); pytest tests/test_readiness.py (4); generated PRODUCTION_READINESS.md section | — |

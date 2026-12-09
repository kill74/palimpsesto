# Readiness matrix (STEP A)

> Gerado de `READINESS_MATRIX.yaml` por `scripts/gen_readiness_matrix.py`. **Não editar à mão.** Status: DONE · PARTIAL · NOT_STARTED · HUMAN_BLOCKED · EXTERNAL. Owner: agent · human · external · environment.
> **B8 / Fase 4: HUMAN-BLOCKED.** Silver é LLM-anotado, nunca gold nem human-verified.

## Briefs disponíveis

- **HARDENING:** summary only (docs/hardening/REPORT.md); WP3-WP11 brief text not in repo
- **LIMITATIONS_CLOSURE:** brief text not in repo; audited via docs/LIMITATIONS.md + docs/limitations.yaml
- **DATA_ACQUISITION:** delivered this session (docs/hardening/REPORT.md 12-19)
- **LLM_SILVER:** delivered this session (docs/hardening/REPORT.md 20)

## Contagem por estado

| estado | n |
|---|---|
| DONE | 34 |
| PARTIAL | 3 |
| NOT_STARTED | 0 |
| HUMAN_BLOCKED | 8 |
| EXTERNAL | 5 |

## Contagem por owner

| owner | n |
|---|---|
| agent | 34 |
| human | 7 |
| external | 8 |
| environment | 1 |

**Total: 50 linhas.**

## Matriz

| brief | id | item | owner | estado | evidência | blocker / input |
|---|---|---|---|---|---|---|
| HARDENING | WP1 | auth (none\|api_key\|oidc), RBAC, multi-tenant | agent | **DONE** | pytest tests/test_auth_oidc.py (24), test_rbac.py (15), test_authz_matrix.py (68), test_tenant_scoping.py (10), test_rls.py (9) all pass | — |
| HARDENING | WP1-H | OIDC against a real IdP | external | **EXTERNAL** | mocked JWKS (respx) only; REPORT §6 | IdP issuer/audience/JWKS URL + client credentials (verifier: make verify-oidc) |
| HARDENING | WP1-F1..F5 | RLS fail-closed, separated roles, py3.12/13, bandit B110, coverage note | agent | **DONE** | REPORT §9; migrations 004_rls; tests/test_rls_integration.py green in `pytest -m integration` (11 passed, 2 skipped) | — |
| HARDENING | WP1-PROD | production non-superuser DB role + RLS proof | external | **HUMAN_BLOCKED** | REPORT §4.1, §6; local role checks exist | production PostgreSQL role (NOSUPERUSER NOBYPASSRLS) + PALIMPSESTO_REQUIRE_RLS=true (verifier: make verify-db-role) |
| HARDENING | WP2.1 | CORS allowlist + prod fail-fast | agent | **DONE** | pytest tests/test_cors.py | — |
| HARDENING | WP2.2 | rate limiting | agent | **DONE** | pytest tests/test_rate_limit.py (12, incl. real Redis in CI); PR #20 | — |
| HARDENING | WP2.7 | pip-audit gate | agent | **DONE** | pip-audit --skip-editable => no known vulnerabilities | — |
| HARDENING | WP-docs | full documentation + docs gate | agent | **DONE** | make docs-check (interrogate 100%, mkdocs --strict, drift) passes | — |
| HARDENING | WP3-WP8 | other hardening packages | external | **EXTERNAL** | no record in REPORT.md | the HARDENING brief text (WP3-WP8) to enumerate items |
| HARDENING | WP9 | backup + restore drill | external | **PARTIAL** | scripts/ops/backup_restore.py + nightly-drill.yml + deploy/postgres PITR; local restore_drill gate PASS (migrations/rows/hash/RLS). Not prod RPO/RTO | production/staging restore drill + RPO/RTO (verifier: make restore-drill-remote) |
| HARDENING | WP10-WP11 | remaining hardening packages | external | **EXTERNAL** | no record | brief text |
| HARDENING | HUMAN-GDPR | GDPR/DPIA/retention legal decisions | human | **HUMAN_BLOCKED** | REPORT §7; docs/legal templates | data-protection decisions + retention policy (verifier: make gdpr-inventory) |
| LIMITATIONS_CLOSURE | LC* | LC0-LC11 brief items | external | **EXTERNAL** | brief text not in repo | PALIMPSESTO_LIMITATIONS_CLOSURE.md |
| LIMITATIONS_CLOSURE | known_at | bitemporal known_at | agent | **DONE** | PR #35 merged; src/palimpsesto/retrieval/temporal.py; pytest tests/test_known_time.py; migration 006 | — |
| LIMITATIONS_CLOSURE | N-M | N<->M alignment + rename | agent | **DONE** | align.py match_kind split/merge + rename, group_id; pytest tests/test_align.py (24) | — |
| LIMITATIONS_CLOSURE | normalization | normalization + non-null section ids | agent | **DONE** | align.py _normalize_text (NFC+ws) + Section.section_id always set; pytest tests/test_align.py | — |
| LIMITATIONS_CLOSURE | numeric | numeric module (reject-only grounding, ReDoS-safe) | agent | **DONE** | summarize.verify_summary_grounded rejects ungrounded; adversarial timing test tests/test_classify.py passes | — |
| LIMITATIONS_CLOSURE | embeddings | embedding fallback chain + change_kind | agent | **DONE** | PR #36 merged; align.py fallback chain; change_kind in temporal/classify.py; pytest tests/test_classify.py + tests/test_align.py | — |
| LIMITATIONS_CLOSURE | nli_failsafe | NLI fail-safe (unverified, never no-contradiction) | agent | **DONE** | eval_contradictions excludes unavailable pairs (None metrics, unverified_rate); pytest tests/test_eval_contradictions.py | — |
| LIMITATIONS_CLOSURE | ocr | OCR opt-in extra | agent | **DONE** | migration 009 + chunks.text_source/ocr_confidence/ocr_engine persisted (up/down/up + alembic check on a populated DB); Section/Chunk/pipeline propagation; search API exposes text_source/ocr_confidence/low_confidence; parse_pdf invokes OCR for scanned pages only when PALIMPSESTO_OCR_ENABLED=true (default off) with explicit ocr_failed errors; low_confidence/text_source aggregated per section and propagated to Change + ChangeResponse (diff API); pytest test_ocr (10) + test_chunking + test_retrieval + test_align; SYNTHETIC OCR (n=5 renders, tesseract 5.5.5+por): exact 5/5, char similarity 1.000, word confidence 0.943 (Wilson 95% for 5/5 ≈ 0.57-1.0) -- NOT real-world accuracy | — |
| LIMITATIONS_CLOSURE | sharepoint_v2 | SharePoint v2 Graph delta sync | agent | **DONE** | connectors/{graph,sharepoint}.py + migration 008 sync-state (RLS); delta(commit=False)/commit for resumability; GraphClient.get_bytes with size limit; ingest/sharepoint_sync.py runs delta -> normal IngestionPipeline with per-item idempotency and token-after-success; CLI `palimpsesto sync sharepoint --dry-run`; admin API POST /admin/sharepoint/sync (RBAC admin, audited, global rate limit, 503 without credentials); pytest test_sharepoint_sync.py (5), test_sharepoint_graph.py (14 incl. live skip), test_admin_sharepoint.py (2), CLI test | — |
| LIMITATIONS_CLOSURE | L8 | human-verified contradiction gold (B8) | human | **HUMAN_BLOCKED** | 0/40; make eval-contradictions blocked | 40 human annotations via make annotate-sample/annotate-contradictions (verifier: make human-progress) |
| LIMITATIONS_CLOSURE | L9 | human benchmark questions + 2nd annotator | human | **HUMAN_BLOCKED** | questions.yaml absent; regenerated draft has 60 items, 60/60 LLM-flagged (saturated) | human review of the regenerated draft + 2nd reviewer (verifier: make build-questions-yaml / make kappa) |
| DATA_ACQUISITION | DA0 | legal pre-flight + manifest validator + polite client | agent | **DONE** | pytest tests/test_data_fetch.py (22); docs/data/SOURCES.md | — |
| DATA_ACQUISITION | DA1 | fetchers + real corpus + PII gate + normal-path ingestion | agent | **DONE** | 14 docs/90 versions ingested; make data-fetch => 90 verified, 0 drift | — |
| DATA_ACQUISITION | DA2 | independent miner + 160 stratified candidates | agent | **DONE** | pytest tests/test_miner.py (13); 160 auto_proposed | — |
| DATA_ACQUISITION | DA3 | constructed temporal QA | agent | **DONE** | regenerated 2026-12-08: 60 clean items (39 value_at, 14 first_version_with, 7 no_evidence) from 65 generated; 5 dropped for answer_leakage; 0 deterministic flags remain; LLM reviewer 60/60 flagged (saturated: 47 reasons are the literal DADO INERTE); pytest tests/test_constructed_questions.py (5); human spot-check tracked by DA3-H | — |
| DATA_ACQUISITION | DA3-H | human spot-check of constructed questions | human | **HUMAN_BLOCKED** | 60/60 LLM-flagged on the regenerated draft (saturated) | human review before questions.yaml (verifier: make build-questions-yaml) |
| DATA_ACQUISITION | DA4 | external NLI validation on licensed dataset | external | **EXTERNAL** | ASSIN licence unknown -> refused; synthetic stand-in only | a human-labelled Portuguese NLI dataset with a verifiable open licence |
| DATA_ACQUISITION | DA5 | human annotation CLI | agent | **DONE** | pytest tests/test_annotate.py (9); make annotate-contradictions | — |
| DATA_ACQUISITION | DA5-H | the human review itself | human | **HUMAN_BLOCKED** | 0 reviews | ANNOTATOR=<human id> (verifier: make human-progress) |
| DATA_ACQUISITION | DA6 | datasheet/results/limitations/CI | agent | **DONE** | docs/data/DATASHEET.md, docs/eval/RESULTS.md, docs/limitations.yaml, CI data-gates | — |
| LLM_SILVER | LS1 | annotator ensemble + manifest + cache | agent | **DONE** | real run qwen2.5:7b@845dbda0ea48; 675 calls; data/silver/annotator_manifest.json | — |
| LLM_SILVER | LS1-IND | model-independent annotators | environment | **PARTIAL** | only one generative model installed (qwen2.5:7b); 2 prompt configs + k=3, declared NOT model-independent | a second LLM family in Ollama for a truly independent annotator |
| LLM_SILVER | LS2 | strict aggregation (+ majority sensitivity) | agent | **DONE** | pytest tests/test_silver.py; 54 llm_silver / 106 needs_human | — |
| LLM_SILVER | LS3 | known-truth controls + pre-committed gate | agent | **DONE** | gate 0.75 committed before run; PA 0.7559, PB 0.8346 => passed | — |
| LLM_SILVER | LS4 | silver system eval + constructed eval | agent | **DONE** | eval_runs persisted; silver P/R/F1 null (no positives); constructed answer_in_context 0.9248 [0.8797,0.9624] | — |
| LLM_SILVER | LS5 | PT-PT question review (LLM flags) | agent | **DONE** | 60 reviewed, 60 flagged on the regenerated draft; 47 reasons are the literal DADO INERTE => reviewer saturated; suggestions not applied | — |
| LLM_SILVER | LS6 | blind human sample prepared | agent | **DONE** | 40-item blind sample; docs/eval/HUMAN_VALIDATION.md | — |
| LLM_SILVER | LS6-H | human review of the sample | human | **HUMAN_BLOCKED** | 0 done | a human reviewer (+ optional second for kappa) (verifier: make human-progress / make kappa) |
| LLM_SILVER | LS7 | licence questions conservative defaults | agent | **DONE** | docs/QUESTIONS.md Q13-Q17 | — |
| LLM_SILVER | LS7-H | licence confirmations | human | **HUMAN_BLOCKED** | decisions pending | maintainer/licensor answers (verifier: make licence-check) |
| LLM_SILVER | LS8 | docs, wording, forbidden-wording test | agent | **DONE** | pytest tests/test_forbidden_wording.py; docs/data/DATASHEET.md | — |
| LLM_SILVER | LS-DELIVERY | PR/CI/merge per §12 | agent | **DONE** | PRs #16-#28 merged; main re-verified | — |
| HARDENING | READY-1 | circuit breaker (half-open) + graceful shutdown + cancellation tests | agent | **DONE** | PR #29; pytest tests/test_llm.py (26 incl. breaker states + cancellation), tests/test_api.py (lifespan close) | — |
| HARDENING | READY-1B | retention/erasure/export + audit log | agent | **DONE** | migration 007 audit_log (append-only, RLS); data_lifecycle.py export/erase/retention; admin API + CLI; pytest tests/test_data_lifecycle.py (7) + test_admin_data.py (6) | — |
| HARDENING | READY-2 | backup scripts + PITR + automated local restore drill | external | **PARTIAL** | local drill PASS; PITR config + nightly workflow present. Prod drill pending | production restore drill + RPO/RTO (verifier: make restore-drill-remote) |
| HARDENING | READY-4 | compose hardening + k8s manifests | agent | **DONE** | kind v0.24 drill 2026-12-08: deploy OK, migration Job 001->009 complete, rolling update + rollback OK, pod uid 1000 non-root read-only FS, PDB allowed 1, NetworkPolicy applied, 2 endpoints; docs/ops/k8s-verification.md; fixed automountServiceAccountToken + Job imagePullPolicy | — |
| HARDENING | READY-5 | branch coverage >=90, mutation testing, fuzz, concurrency, bench | agent | **DONE** | mutation cosmic-ray 8.9 on temporal/classify.py: 271 mutants, 209 killed / 62 survived = 77.12% raw; 44 survivors proven annotation-only by AST containment (scripts/annotation_mutants.py + docs/hardening/mutation_annotation_proof.json, rule fixed before scoring) => adjusted 209/227 = 92.07% (target >=80 met; baseline 57.56%); ratchet make mutation floor 77; branch coverage 94.06% with --cov-branch (921 unit tests; fail_under 85->90 in pyproject + CI), critical modules >=95% (auth 97, rbac 100, db/session 97, data_lifecycle 100, temporal/* >=98, contradictions/* >=99, retrieval/temporal 99); hypothesis properties, 0/20 flaky runs, bench measured | — |
| HARDENING | READY-7 | readiness.py + gates.yaml | agent | **DONE** | scripts/readiness.py + gates.yaml; pytest tests/test_readiness.py; generated readiness pages from recorded status | — |

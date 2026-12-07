# Production readiness

## Gate status (generated)

> Estado de prontidão calculado a partir de gates reais; a fonte de verdade é `docs/hardening/READINESS_MATRIX.yaml`.
> **NOT PRODUCTION READY** enquanto os gates humanos/externos não tiverem evidência.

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

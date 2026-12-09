# Production Readiness & Engineering Hardening

**Verdict (generated): `NOT PRODUCTION READY`.**

> Gerado por `scripts/readiness.py --write`. Não editar à mão.
> A fonte de verdade é `gates.yaml` + `docs/hardening/READINESS_MATRIX.yaml` + `docs/limitations.yaml`.
> Gates agent-owned: **10/10 PASS** (o backlog restante está na matriz). B8 / Fase 4 continua HUMAN-BLOCKED (0/40 human_verified).

Contagens: PASS 10 · FAIL 0 · NOT_VERIFIED 10.

| gate | status | owner | needed input / detail |
|---|---|---|---|
| lint | **PASS** | agent | All checks passed! |
| typecheck | **PASS** | agent | Success: no issues found in 53 source files |
| unit_tests | **PASS** | agent | ========== 921 passed, 4 skipped, 27 deselected, 5 warnings in 5.40s =========== |
| integration_tests | **PASS** | agent | =========== 25 passed, 2 skipped, 925 deselected, 1 warning in 3.08s =========== |
| bandit | **PASS** | agent |  |
| pip_audit | **PASS** | agent | palimpsesto distribution marked as editable |
| secret_scan | **PASS** | agent | secret scan: clean |
| docs | **PASS** | agent | make[1]: Leaving directory '/home/guilhermesales/Projects/palimpsesto' |
| b8_refusal | **PASS** | agent | } |
| restore_drill | **PASS** | agent | running Postgres + a seeded source DB |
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

## Human / external work

See [`docs/HUMAN_TODO.md`](HUMAN_TODO.md) (generated from `gates.yaml`).

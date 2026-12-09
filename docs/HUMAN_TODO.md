# O que falta ao humano (gerado)

> Gerado por `scripts/gen_human_todo.py` a partir de `gates.yaml` + `docs/hardening/gate_status.yaml`. **Não editar à mão.**
> Veredicto: **NOT PRODUCTION READY**. Gates agent-owned: **todos PASS**. B8 / Fase 4 continua HUMAN-BLOCKED (0/40 `human_verified`).
> Gates não verificados: 10 (PASS 0 · FAIL 0 · NOT_VERIFIED 10).

## Humano

### 1. Anotar 40 pares de contradições (desbloqueia o B8) (`b8_annotations`)
- **Precisas de:** 40 human annotations: make annotate-sample && make annotate-contradictions ANNOTATOR=<id>
- **Verificar com:** `make human-progress`
- **Runbook:** `docs/eval/HUMAN_VALIDATION.md`
- **Evidência esperada:** >=40 human_verified pairs in benchmark/data/contradiction_gold.yaml

### 2. Segundo revisor humano para concordância (κ) (`second_reviewer`)
- **Precisas de:** a second human reviewer (PROFILE=reviewer2) for kappa
- **Verificar com:** `make kappa`
- **Runbook:** `docs/eval/HUMAN_VALIDATION.md`
- **Evidência esperada:** Cohen's kappa reported from two human annotators

### 3. Rever as 150 perguntas construídas (`question_review`)
- **Precisas de:** rewrite/verify the 150 constructed questions (149 LLM-flagged)
- **Verificar com:** `make build-questions-yaml`
- **Runbook:** `docs/eval/QUESTIONS_REVIEW.md`
- **Evidência esperada:** data/benchmark/questions.yaml built only from human-reviewed items

### 4. Confirmar licenças (docs/QUESTIONS.md Q13–Q17) (`licences`)
- **Precisas de:** confirm docs/QUESTIONS.md Q13-Q17 (DRE, ASSIN, PORTULAN, section 12 spec, EUR-Lex)
- **Verificar com:** `make licence-check`
- **Runbook:** `docs/QUESTIONS.md`
- **Evidência esperada:** docs/data/LICENCE_DECISIONS.yaml with approve/deny + evidence URL per source

### 5. Decisões GDPR/DPIA, retenção e anonimização (`gdpr`)
- **Precisas de:** GDPR/DPIA retention and legal decisions
- **Verificar com:** `make gdpr-inventory`
- **Runbook:** `docs/legal/GDPR.md`
- **Evidência esperada:** signed retention/DPIA decisions in docs/legal/

## Externo (credenciais/infra)

### 6. IdP OIDC real (issuer/audience/JWKS + credenciais) (`oidc_idp`)
- **Precisas de:** real IdP issuer/audience/JWKS + client credentials
- **Verificar com:** `make verify-oidc`
- **Runbook:** `docs/ops/oidc.md`
- **Evidência esperada:** verify-oidc PASS against the real IdP (discovery + JWKS + token claims)

### 7. Role de BD de produção não-superuser + REQUIRE_RLS (`prod_db_role`)
- **Precisas de:** production PostgreSQL non-superuser role + PALIMPSESTO_REQUIRE_RLS=true
- **Verificar com:** `make verify-db-role`
- **Runbook:** `docs/ops/db-roles.md`
- **Evidência esperada:** verify-db-role PASS (NOSUPERUSER, NOBYPASSRLS, FORCE RLS, cross-tenant probe empty)

### 8. TLS, domínio e reverse proxy/ingress (`tls_domain`)
- **Precisas de:** TLS certificates + domain + reverse proxy/ingress
- **Verificar com:** `make verify-tls HOST=<host>`
- **Runbook:** `docs/ops/tls.md`
- **Evidência esperada:** verify-tls PASS (chain, expiry, HTTPS redirect, security headers)

### 9. Drill de restauro em staging/produção + RPO/RTO (`prod_restore`)
- **Precisas de:** production/staging restore drill + RPO/RTO definitions
- **Verificar com:** `make restore-drill-remote`
- **Runbook:** `docs/ops/restore-drill.md`
- **Evidência esperada:** restore drill evidence with timings + RPO/RTO filled in docs/ops/rpo-rto.md

### 10. Credenciais SharePoint/Graph + confirmar delta-sync (`sharepoint`)
- **Precisas de:** SharePoint/Graph credentials + confirm the delta-sync assumption
- **Verificar com:** `make verify-graph`
- **Runbook:** `docs/ops/sharepoint-graph.md`
- **Evidência esperada:** live Graph contract test PASS (skipped without credentials)

## Comandos de estado

```bash
make readiness      # corre os gates e regenera esta página
make human-todo     # regenera esta página a partir do último registo
python scripts/readiness.py --list   # todos os gates
```

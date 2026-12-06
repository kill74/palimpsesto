# O que falta ao humano (por ordem de importância)

> **Estado: B8 / Fase 4 — HUMAN-BLOCKED (0/40 `human_verified`).** O lado AI-fazível está feito;
> isto é o que só um humano ou infraestrutura real podem completar. Veredito: **NÃO PRONTO PARA PRODUÇÃO**
> enquanto estes gates não tiverem evidência (`PRODUCTION_READINESS.md`, `docs/hardening/READINESS_MATRIX.md`).

## 1. Anotar 40 pares (desbloqueia o B8) — ~20 min (ESTIMATIVA)
```bash
make annotate-sample N=40
make annotate-contradictions ANNOTATOR=<o-seu-id-humano> ARGS="--blind"
make annotate-contradictions ANNOTATOR=<o-seu-id-humano> ARGS="--export"
```
- O id tem de ser humano (nunca `llm:*`). É resumível e autoguarda.
- Sem revisões reais o CLI recusa escrever `contradiction_gold.yaml`; `make eval-contradictions` continua a recusar certificar B8.
- Guia: `docs/eval/HUMAN_VALIDATION.md`.

## 2. Segundo revisor para concordância (κ)
```bash
make annotate-contradictions ANNOTATOR=<2.º-id> PROFILE=reviewer2 ARGS="--blind"
```
Sem segundo humano, o relatório diz «agreement not measurable». Um colega/orientador serve.

## 3. Rever as 150 perguntas construídas
- 149/150 foram sinalizadas pela revisão LLM (`ambiguous`, `answer_leakage`): `data/silver/questions.review.yaml` (sugestões, não aplicadas).
- Reescrever/verificar a naturalidade e correção PT-PT e marcar como revistas antes de criar `questions.yaml`. O gold das respostas é derivado mecanicamente e não deve ser alterado à mão.

## 4. Confirmar licenças (`docs/QUESTIONS.md` Q13–Q17)
- Q13 DRE · Q14 ASSIN/ASSIN 2 · Q15 PORTULAN · Q16 especificação §12 ausente · Q17 EUR-Lex (WAF).
- Decisão por omissão = **não usar**. Nada será usado sem termos verificáveis.

## 5. Infraestrutura e segurança (produção)
- **IdP OIDC real:** issuer/audience/JWKS + credenciais; `PALIMPSESTO_AUTH_MODE=oidc`.
- **Role de BD de produção:** PostgreSQL não-superuser, `NOBYPASSRLS`; `PALIMPSESTO_REQUIRE_RLS=true`.
- **TLS/domínio:** certificados + reverse proxy/ingress.
- **Secrets manager** e rotação (nunca `.env` em produção).
- **Drill de restauro real** (staging/prod): o drill local passou (migrações/linhas/hash/RLS), mas RPO/RTO e o arquivo WAL/PITR só se provam em produção (`docs/ops/backup-restore.md`).

## 6. SharePoint v2 / GDPR
- Credenciais SharePoint/Graph e **confirmação** do pressuposto de delta-sync antes de implementar a sério.
- Decisões de GDPR/DPIA, retenção e anonimização.

## Comandos de estado
```bash
python scripts/readiness.py            # tabela de gates (PASS/FAIL/NOT_VERIFIED)
python scripts/readiness.py --list     # todos os gates e o que falta
make eval-contradictions              # continua bloqueado até ≥40 human_verified
```

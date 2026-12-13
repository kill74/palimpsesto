# Limitações conhecidas (honesto)

> **NÃO pronto para produção.** Ver [`hardening/REPORT.md`](hardening/REPORT.md). O que segue é o que **não** está implementado ou **não** foi verificado.

## Não implementado (de facto no código)

- **`known_at` / tempo-de-conhecimento:** implementado como `known_from`/`known_to` com o filtro `known_as_of` em `/search` e `/ask` (ADR 0002), ao lado do **tempo válido** (`valid_from`/`valid_to`, `as_of`); **não** exposto nos endpoints de diff/contradições, e a reconstrução histórica aproxima um `valid_to` explícito substituído depois.
- **Split/merge N↔M:** **rastreados** (`match_kind` split/merge + `group_id`, com o estado `added`/`removed` mantido) e **rename** detetado; a classificação de cada parte segue 1↔1 (metadados, não fusão de mudanças).
- **RLS em produção real / restauro-RLS:** verificado contra PostgreSQL 16 real e role não-superuser; **prova em produção real = humano (§4)**. RLS só vincula role **não-superuser sem `BYPASSRLS`**; SQLite sem RLS.
- **`nli_score` não é probabilidade calibrada;** `nli_status=unavailable` = NLI indisponível, não "não contradição". Sem calibração (REPORT §4).
- **Rate limiting in-memory por-processo;** multi-worker precisa store partilhado (Redis); não há endpoint `/login` (auth por header; tier estrito para não-autenticados).
- **`palimpsesto health` / pool:** asyncpg cross-loop tratado; ver troubleshooting.
- **`DEPRECATED` CORS `*` em produção;** proibido. CORS allowlist obrigatória.
- **OIDC contra IdP real** não testado (respx/mocks; humano §4 secrets/IdP); **JWKS síncrono** nota.
- **`known_at`**: `known_as_of` em `/search`, `/ask`, `/diff`, lista `/contradictions` e sugestões supersedes (ADR 0003; omitido = resolução legacy por conteúdo no diff); diff por datas (`as_of_a`/`as_of_b`) resolve pelo intervalo válido armazenado, sem reconstrução `eff_valid_to` (adenda ADR 0003); watch-folder deteta alterações por `(tamanho, mtime_ns)` — edição com igual tamanho+mtime pode escapar, e a estabilidade em 2 polls atrasa a ingestão um ciclo; verificação de evidence pack salta (`SKIP`) snapshots em falta, sem falhar o pacote. N↔M (só metadados `match_kind`/`group_id`, classificação 1↔1); revogação é **só-estado** (operator withdrawal via `POST .../revoke|reactivate`): `valid_to`/intervalo de conhecimento intactos, pelo que consultas `known_as_of` históricas posteriores à revogação também excluem a versão (o filtro de estado é o estado atual, mesma classe de aproximação do ADR 0002); fim de validade numa data expressa-se por `valid_to`/`substituida`, não por revogação.
- **Backups/restauro (RUNBOOK, WP9):** `docs/ops/runbook-pointers.md`; nada inventado.
- **`docs/`... **não produção.**

## Dados reais (DA0–DA6, 2026-12-05) — estado honesto

- **Corpus real:** 14 documentos / 90 versões da Wikipédia PT (dumps; CC BY-SA), 1 excluído por PII, ingeridos pelo pipeline normal no tenant `benchmark`. EUR-Lex bloqueado por AWS WAF; DRE sem termos verificáveis; ASSIN/ASSIN2 recusados por licença `unknown` (`docs/data/SOURCES.md`, `docs/QUESTIONS.md` Q13–Q17).
- **L8 — HUMAN-BLOCKED:** 160 candidatos `auto_proposed` com proveniência, **0/40 `human_verified`**; `make eval-contradictions` recusa certificar B8.
- **L9 — HUMAN-BLOCKED:** 150 itens `constructed` (`questions.draft.yaml`, spans verificados), **0 perguntas escritas/revistas por humano**; §12 exige 2.º anotador → `questions.yaml` não escrito.
- **Validação externa:** indisponível (nenhum dataset humano licenciado); o run com stand-in sintético imprime «EXTERNAL VALIDATION — NOT B8».
- Detalhe: `docs/limitations.yaml`, `docs/data/DATASHEET.md`, `docs/eval/RESULTS.md`.

## Não verificado / por confirmar (humano §4)

Gold sets anotados; drill de restauro + RLS pós-restauro; secrets management + IdP + rotação + TLS + role não-superuser; GDPR/DPIA/retenção; performance sob carga real (KNN `probes`/`lists`/HNSW); `nli_status` em produção; calibração. **Nada pushed; PR só com aprovação.** Ver `docs/hardening/FINDINGS.md` + `docs/QUESTIONS.md`.

---
*Source of truth: `docs/hardening/REPORT.md`, `docs/hardening/FINDINGS.md`, `docs/QUESTIONS.md`.*

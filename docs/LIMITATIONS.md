# Limitações conhecidas (honesto)

> **NÃO pronto para produção.** Ver [`hardening/REPORT.md`](hardening/REPORT.md). O que segue é o que **não** está implementado ou **não** foi verificado.

## Não implementado (de facto no código)

- **`known_at` / tempo-de-conhecimento:** só há **tempo válido** (`valid_from`/`valid_to`, `as_of`). `known_at` **não** implementado. (Nota `known_at` no modelo.)
- **Split/merge N↔M:** alinhamento é **1↔1**; 1→N / N→1 não rastreados.
- **RLS em produção real / restauro-RLS:** verificado contra PostgreSQL 16 real e role não-superuser; **prova em produção real = humano (§4)**. RLS só vincula role **não-superuser sem `BYPASSRLS`**; SQLite sem RLS.
- **`nli_score` não é probabilidade calibrada;** `nli_status=unavailable` = NLI indisponível, não "não contradição". Sem calibração (REPORT §4).
- **Rate limiting in-memory por-processo;** multi-worker precisa store partilhado (Redis); não há endpoint `/login` (auth por header; tier estrito para não-autenticados).
- **`palimpsesto health` / pool:** asyncpg cross-loop tratado; ver troubleshooting.
- **`DEPRECATED` CORS `*` em produção;** proibido. CORS allowlist obrigatória.
- **OIDC contra IdP real** não testado (respx/mocks; humano §4 secrets/IdP); **JWKS síncrono** nota.
- **`eval_runs` global** (sem tenant); `known_at`; N↔M; `POST /documents/{id}/versions` reactivação `REVOGADA`→`VIGENTE` só com... (ver `_update_version_status`; não verificado profundamente).
- **Backups/restauro (RUNBOOK, WP9):** `docs/ops/runbook-pointers.md`; nada inventado.
- **`docs/`... **não produção.**

## Não verificado / por confirmar (humano §4)

Gold sets anotados; drill de restauro + RLS pós-restauro; secrets management + IdP + rotação + TLS + role não-superuser; GDPR/DPIA/retenção; performance sob carga real (KNN `probes`/`lists`/HNSW); `nli_status` em produção; calibração. **Nada pushed; PR só com aprovação.** Ver `docs/hardening/FINDINGS.md` + `docs/QUESTIONS.md`.

---
*Source of truth: `docs/hardening/REPORT.md`, `docs/hardening/FINDINGS.md`, `docs/QUESTIONS.md`.*

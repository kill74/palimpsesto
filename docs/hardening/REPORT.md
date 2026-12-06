# Relatório de hardening — WP1 (authN/Z + multi-tenant + RLS)

**Brief:** Production Hardening Brief · **WP1** · **Branch:** `hardening/wp1-auth-tenancy` ← `hardening/baseline` ← `main`
**Commits (WP1):** `1221cc7`(C1) `90144b6`(C2) `392758d`(C3) `096bca1`+`3767741`(C4) `847f2ae`(B608) `2ba4ca9`(C5) `5fcc22f`(C6) `e9286cb`(C7-RLS) + este (docs) · **idioma:** docs PT-PT, código/commits inglês
**Baseline:** `docs/hardening/BASELINE.md` (commit `1b643a4`, `main` `3320049`; lint✅ mypy✅ 304+2; cov71%; bandit M0/H0 L1; pip-audit só editable) · **Data:** 2026-12-04 · Python 3.15.2 local / 3.12 CI

> Princípio: **nada inventado**. Cada número abaixo foi produzido por comando real nesta data. O que não foi verificado está em §"Não verificado". PT-PT.

## 1. Gate do WP1 (output real, nesta data, tree `hardening/wp1-auth-tenancy`)

### `make lint`
```
ruff check src/ tests/ benchmark/
All checks passed!
Lint passed
```

### `mypy --strict src/`
```
pyproject.toml: note: unused section(s): module = ['alembic.*', 'pypdf.*', 'uvicorn.*']
Success: no issues found in 41 source files
```
**Sem erros suprimidos; nada novo suprimido neste WP.** `mypy --strict` passa sem adicionar `# type: ignore`/`# nosec`/`# noqa`; 3 `# type: ignore` **pré-existentes** justificados (scipy `import-untyped`, `arg-type`, `assignment`); `# noqa: BLE001` pré-existentes (testes adversarial + `/ask`); `|| true` não usado. `pyjwt[crypto]>=2.13.0`.

### `make test`
```
======================= 430 passed, 3 warnings in 3.12s ========================
Tests passed
```
(C6=416→C7=430: +7 `test_rls` +7 `test_rls_integration`.) `make test` (`pytest tests/ -v --tb=short` **sem** `-m`) corre unit+integração — 430 neste env (PG+Ollama up); subset unit puro `pytest -m "not integration"` = **421** +9 deselected. CI usa `-m not integration` + `-m integration` em processos separados (asyncpg: não misturar no mesmo run).

### `make test-integration` (Postgres real, `make up` + `alembic upgrade head`)
```
====================== 9 passed, 421 deselected in 1.60s ========================
Integration tests passed
```
(2 existentes + 7 `test_rls_integration`; WP1 não reduziu integração.)

### `bandit -r src/ -ll` (gate: 0 Medium/High)
```
Run metrics:
    Total issues (by severity):
        Undefined: 0
        Low: 1
        Medium: 0
        High: 0
    Total issues (by confidence):
        Undefined: 0
        Low: 0
        Medium: 0
        High: 1        <- severidade NÃO é High; é confidence
Files skipped (0):
```
**0 Medium / 0 High.** O **1 Low pré-existente** `B110` try/except/pass `nli_transformers.py` (baseline; intocado). **B608** eliminado (cláusula COALESCE estática; f-string SQL do `verify` removido; `set_config` parametrizado; `_is_sqlite_url` estático).

### `pip-audit` (gate §WP2.7; aqui confirmado sem novas vulns)
```
Name        Skip Reason
----------- -------------------------------
palimpsesto distribution marked as editable
```
**Sem vulnerabilidades.** Único aviso: o próprio pacote `palimpsesto` editável (não é CVE; gap conhecido → WP2.7 usar `pip-audit --skip-editable`, como CI já faz; **não** suprimir).

### Cobertura (`make test-cov`, gate não decrescente em módulos tocados)
```
Required test coverage of 65.0% reached. Total coverage: 75.69%
======================= 430 passed, 3 warnings in 3.52s ========================
```
Baseline **71%** → **75.69%**. `db/session.py` **81%→85%**; `api/rbac.py` novo coberto; `alembic` fora do cov; módulos tocados não descem. (`mypy --strict src/`, `pip-audit`, `bandit -ll` integrados no CI `.github/workflows/ci.yml`.)

### Migrações Alembic (up + down + up, BDs reais; **nunca** editadas 001/002; novas a partir de 003)
- **003** (`tenant_id`): BD limpa (up/down/up) + BD semeada 001+002 (backfill→`default`, downgrade preserva dados, re-upgrade ok); dev DB→head. (C3)
- **004_rls** (`alembic downgrade -1 && alembic upgrade head` nesta data): downgrade `DROP POLICY` + `NO FORCE` + `DISABLE RLS`, dados intactos; re-upgrade recria; políticas nas 4 tabelas; `relrowsecurity`+`relforcerowsecurity`=t; `eval_runs` global. Verificado em BD `palimpsesto` + `rls_measure` (50k linhas). (C7)
- Working `downgrade()` em ambas. DB default tenant `'default'`.

## 2. O que mudou no WP1 (resumo; detalhe no ADR-0001)

- **C1** `config.py`: `auth_mode=none|api_key|oidc`, `require_auth` legado→`api_key`, `oidc_*`, `default_tenant`, `environment`, `require_rls`, `effective_auth_mode`, `fail_fast_if_insecure_production` (prod recusa `none`, exige segredos; `PALIMPSESTO_*`, defaults retrocompatíveis); `.env.example`.
- **C2** `api/auth.py`: `Principal`/`Role`, `validate_oidc_token` (assinatura+iss+aud+exp+nbf, allow-list, sem `none`, tenant obrigatório, roles/scopes, 401 genérico, `WWW-Authenticate`), `JwksCache` (TTL + refresh rate-limited + serve-stale), `auth_context`, `pyjwt[crypto]>=2.13.0`.
- **C3** migração `003_tenant_id` + `tenant_id` no modelo + `BigIntId`.
- **C4** `db/session.py`: camada1 `do_orm_execute` + `with_loader_criteria`, `before_flush`, `get_db`→principal, `raw_tenant_params`, COALESCE em 5 raw queries; `tests/test_tenant_scoping.py`.
- **C5** `api/rbac.py`: `ENDPOINT_ROLES` 16 ops + `enforce_endpoint_role` fail-closed; router-level; `tests/test_rbac.py`.
- **C6** `tests/test_authz_matrix.py`: matriz por-rota (OpenAPI), 16-casos credenciais, isolamento cross-tenant E2E, captura de logs sem segredos; fix override `get_db`.
- **C7-RLS** migração `004_rls`, `app.tenant_id` LOCAL, `verify_rls_binding`, `PALIMPSESTO_REQUIRE_RLS`, testes; `tests/conftest.py` disposal de pool.
- `docs/adr/0001-auth-and-tenant-isolation.md`, `.env.example`, README (segurança), `auth.py` docstring `_enforce_endpoint_role`→`enforce_endpoint_role`.

## 3. Evidência de isolamento (gate verificável)

- **Per-rota:** matriz por todas as 16 ops OpenAPI (não-infra): principal fraco→403 **antes** de validação; admin→nunca 401/403; infra `/`,`/health` fora; HEAD→GET.
- **Credenciais:** 16 casos (none/api_key/oidc × variants incl. `alg=none`, `alg=HS256`, expirado, `aud`/`iss` errados, tenant em falta, sem roles, sem header, lixo, chave errada) → 401 vs 403 exato; detalhe `unauthorized`; nunca segredo.
- **Cross-tenant:** tenant B vazio/fetch404/**delete404 admin**; tenant A intacto (C6); **RLS puro SQL raw sem cláusula** só-próprio-tenant + UPDATE/DELETE no-op + INSERT mismatch rejeitado + sem resíduo GUC + `verify_rls_binding` (C7).
- **Logs:** 401/403 e api-key falha não emitem chave/token.

## 4. Achados / problemas encontrados (honestidade)

1. **`POSTGRES_USER` (docker + CI) = superuser** → RLS inerte; `FORCE` não chega. Resolução doc + `PALIMPSESTO_REQUIRE_RLS` + teste probe não-superuser. **Produção: role NÃO-superuser + `NOBYPASSRLS`.**
2. **`current_setting('app.tenant_id', true)` devolve `''`, não NULL** após reset LOCAL em conexão pooled → política `NULLIF(...,'')`. (C7)
3. **`SET LOCAL` não aceita bind param** → `set_config(..., true)` parametrizado. (C7)
4. **`SET ROLE` persiste na conexão pooled** (session-level) → não usado em produção; teste reset. (C7)
5. **RLS ativo + não-superuser + GUC vazio → KNN seq scan** (planner não prova no-op); produção define GUC sempre → ivfflat mantido. (C7; nuance honesta)
6. **Dados sintéticos degenerados** (50k embeddings idênticos por subquery PG não-correlacionada) colapsam ivfflat→0 linhas; corrigido; pressuposto vetores reais. (C7)
7. **`current_setting`/`name` types**, `= ANY(:names)` casts, `pg_policies`. (C7)
8. **SQLAlchemy asyncpg + `pool_pre_ping` cross-event-loop** ("Future attached to a different loop"/"Event loop is closed") — pool poisoning entre loops (TestClient/CLI); resolução disposição de pool por teste. **Achado extra:** sem as minhas mudanças, em `main`, `test_api`→`test_cli`, o `SELECT 1` falhava **dentro** de try→exit0 (teste passava vacuamente); o `set_config` nosso revelou a causa. (pré-existente; não introduzido; gate verde)
9. **Segfault nativo asyncpg/SSL em Python 3.15** durante `pytest --cov=palimpsesto.db.session`:**reproduzido em `main` puro**; não ocorre no gate oficial (`make test/test-cov` = `--cov=palimpsesto`); ambiente, não regressão. Registado.
10. **`pip-audit` editable** (não vuln) → WP2.7 `--skip-editable`. **bandit Low B110** pré-existente. **mypy `note` sections** não-erro.

## 5. Não regressões conhecidas (pré-existentes, não introduzidas)

- `tests/test_cli.py::test_ingest_command` falha quando `test_cli.py` corre **isolado**; **reproduzido em `main` puro (`3320049`)**; suite completa verde. (Causa: pool cross-loop §4.8; flake documentado na baseline.)
- asyncpg stale-loop (§4.8); segfault §4.9; editable §4.10; B110 §1.
- **Gate WP1 verde nesta data** (§1) → não-bloqueante.

## 6. Não verificado / limitações honestas

- **OIDC contra IdP real** (Keycloak/Auth0): respx + chaves geradas localmente; sem teste de integração a um IdP de produção. (§4 humano secrets/IdP)
- **RLS em role não-superuser de produção real:** verificado com role probe não-superuser contra PG real + `require_rls` lógica; não com topologia prod completa. 
- **Performance RLS sob carga real:** medição sintética 50k; sem benchmark de produção; KNN recall ivfflat/`probes`/`lists`/HNSW fora do WP1.
- **`known_at`** fora; **`require_rls`** não re-checka periodicamente (só startup); LOCAL GUC reseta após mid-session commit (camadas1+2 seguram).
- **`SET LOCAL` + `set_config`** em pooling: verificado; outros pools (PgBouncer transaction-mode) não testados.

## 7. Pendente — itens humanos (§4 do brief; **não** feitos por mim)

- **Gold sets** anotados por humano (extração/alinhamento/contradições/QA PT-PT) — sem dados reais, `make eval`/`eval-contradictions` continuam bloqueando; **nada inventado**.
- **Drill de restauro/backup** em staging com Postgres+pgvector real + `pg_dump` restore + `alembic upgrade` + verificação RLS pós-restauro (WP9 §4).
- **Secrets management / IdP** (Keycloak/Auth0), rotação, TLS, `PALIMPSESTO_API_KEY` real, JWKS TLS; produção `auth_mode!=none`, `environment=production`, `require_rls=true`, role não-superuser; nunca comitar `.env`.
- **GDPR/DPIA, consentimento, retenção, anonimização** sobre dados pessoais em documents (multi-tenant agora), decisões jurídicas.
- Nada pushed; PR só com aprovação explícita.

## 8. Artefatos

- Migrações: `alembic/versions/003_tenant_id.py`, `004_rls.py`. Código: `api/auth.py`, `api/rbac.py`, `api/main.py`, `config.py`, `db/session.py`, `db/models.py`, `retrieval/temporal.py`, `contradictions/candidates.py`.
- Testes: `test_auth_oidc`, `test_rbac`, `test_authz_matrix`, `test_tenant_scoping`, `test_rls`, `test_rls_integration`, `test_config`, +conftest disposal.
- Docs: `docs/adr/0001-auth-and-tenant-isolation.md`, `docs/hardening/BASELINE.md`, este ficheiro, `.env.example`, `README`.
- Outputs raw desta data em `/tmp/opencode/gate_output.txt` (não versionado; conteúdo copiado verbatim em §1).

## 9. WP1 fix-ups (pedido explícito do utilizador; nada pushed)

**Branch `hardening/wp1-auth-tenancy`.** Gate re-executada; output real desta data.

### WP1-F1 — RLS fail-closed (antes: no-op sem GUC; **migração 004 reescrita**)
- **Política `tenant_isolation`:** `tenant_id::text = NULLIF(current_setting('app.tenant_id', true), '')`. **GUC vazio/ausente → `tenant_id = NULL` → 0 linhas (FAIL-CLOSED).** `''` tratado como vazio (pooled `SET LOCAL` reseta para `''`, não NULL). `USING`+`WITH CHECK`.
- **Bypass explícito + auditado:** `OR (EXISTS (SELECT 1 FROM pg_roles WHERE rolname='rls_bypass') AND pg_has_role(current_user,'rls_bypass','MEMBER'))`. `EXISTS` (pg_has_role erra com role inexistente). **Bypass NÃO é GUC** — **PG16 `GRANT SET ON PARAMETER` não restringe GUC custom `app.*` (testado)**; por role **não é auto-concedível** (`GRANT rls_bypass TO app`→permission denied, testado); `app` **não** é membro. `set_rls_bypass(actor,reason)` recusa não-membros + **audita** `palimpsesto.audit`. **Migrações** como `migrator`; `alembic/env.py` audita `role`/`rls_bypass_member`. **Sem tenant → 0 linhas; conexões raw/admin precisam de role `migrator`/`rls_bypass`, não no-op.**
- `verify_rls_binding` reforçado (rejeita `rolsuper`/`rolbypassrls`/`rls_bypass`-member; exige role; `PALIMPSESTO_REQUIRE_RLS`→fail-fast). ADR-0001 atualizado. **Q2 KNN re-medido sob política final:** `Index Scan idx_chunks_embedding` ~12ms + `pg_authid`; `Rows Removed by Filter`. **v1→v2 modo(b):** unscoped+seqscan→**fail-closed 0 linhas**. 
- **`make test`:** `-m not integration`; integração separada **como `app`**.

### WP1-F2 — roles separados `migrator`/`app` (não-superuser, `NOBYPASSRLS`)
- `rls_bypass` NOLOGIN; `migrator` (member, **dono** + `GRANT CREATE schema` + `ALTER DEFAULT PRIVILEGES...GRANT app`); `app` não-member + `GRANT ALL`; `NOBYPASSRLS`; `NOSUPERUSER`. `migrator` corre Alembic (migration **001 `CREATE EXTENSION IF NOT EXISTS` no-op sem superuser**; testado); app só lê/escreve. 
- `docker-init.sql` (compose fresh-volume) + `docker-compose.yml` app role + **`docker-compose.production.yml`** (`PALIMPSESTO_ENVIRONMENT=production`, **`PALIMPSESTO_REQUIRE_RLS=true`**, auth hints) + `PALIMPSESTO_REQUIRE_RLS=true` **perfil production**. **CI**: provisiona roles, migra como `migrator`, **testes como `app`**; **unit-tests `-m not integration` sem `PALIMPSESTO_DATABASE_URL=app`** (não quebrar `test_default_settings`). `PALIMPSESTO_DATABASE_URL` app vs `DATABASE_URL` migrator. `env.py` audit micro-txn committed. 
- **Corrigido pré-existente:** `docker-compose`/CI `POSTGRES_USER|DB=palipsesto`→**`palimpsesto`**. 
- **`alembic env.py` commit:** audit antes de `context.begin_transaction` **não commitava**; corrigido micro-txn.

### WP1-F3 — Python **3.12/3.13** fixo + reproducível
- `requires-python=">=3.12,<3.14"`, Dockerfile `python:3.12-slim-bookworm`, **CI `['3.12','3.13']`**. **pin `fastapi==0.165.0`** (fresh3.12 puxava fastapi0.165.1+otel1.46.0 incompatíveis→500; verificado). **Gate re-executada Python 3.12.16 (`mise`):** ruff✅ mypy `--strict`(41)✅ **`pytest -m not integration --cov`: 440 passed + cov 73.38%**✅ **`-m integration`(app): 11+1 skipped**✅ **bandit `-ll` 0/0/0**✅ **pip-audit `--skip-editable`**✅. (3.15 local também verde.)
- *honesto:* `StarletteDeprecationWarning: httpx2` pré-existente (não-erro); CI não executável localmente.

### WP1-F4 — bandit B110 + `test_ingest_command` + CLI
- **B110 `nli_transformers`: corrigido** (remover `try/except/pass` redundante; torch já exigido por `from_pretrained`; **guard externo** `logger.warning`+`_available=False`, **nada suprimido**). bandit **Low0/Med0/High0**. 
- **`test_ingest_command` causa-raiz:** asyncpg pool + **`asyncio.run` cross-event-loop** + `pool_pre_ping` ("Future attached to a different loop"/"Event loop is closed"); WP1 fix = conftest `_dispose_shared_db_pool` por teste; `test_cli` isolado **16/16**; **não quarentenado**. 
- **CLI `palimpsesto health`:** `SELECT 1` **não engolido** → print + `raise` → **exit non-zero**; teste `test_health_command_fails_when_select1_fails`. *(Antes `except→print→exit0` vacuamente + mascarava `_bind_rls_tenant`/asyncpg.)*

### WP1-F5 — REPORT coverage check (pedido); verificação + implementação
| Requisito | Onde (teste + REPORT) |
|---|---|
| **cross-tenant parametrizado por rota OpenAPI** | `test_authz_matrix.py::test_cross_tenant_isolation_per_route` — `@pytest.mark.parametrize(API_OPERATIONS)` **16 routes**: tenant-B admin, marcador `TENANT_A_SECRET_MARKER` nunca na resposta + tenant-A intacto. + `TestCrossTenantIsolation`. |
| **matriz papel×endpoint** | `test_rbac.py` unit role matrix (`reader`/`editor`/`admin`, `_WEAK_ROLES_FOR`, registry↔OpenAPI both ways, unregistered→403, missing-route→403) + `test_authz_matrix` `test_every_openapi_route_rejects_weak_principal` / `...passes_sufficient_principal`. |
| **token (alg=none, aud, exp)** | `test_auth_oidc` + `test_authz_matrix::test_credential_matrix` (16-cases incl. `alg=none`, `HS256`, `exp`, `nbf`, `aud`, `iss`, missing tenant, no roles, malformed, wrong key, missing header, garbage; 401 vs403; nunca segredo). |
| **log sem segredos** | `test_authz_matrix::TestSecretFreeLogging` (token/key nunca em logs; 401/403/api_key) + `test_auth_oidc`. |
| **migração 004 sobre BD semeada** | verificado `mig004_seed` (migrator): `alembic upgrade 003`→seed 2 tenants→**004 →4 policies, dados intactos**→`downgrade -1`→0 policies, intacto→`upgrade`. + `test_rls_integration`. Output abaixo. |
| camada ORM/raw + cláusula COALESCE + static guard | `test_tenant_scoping`. | **camada RLS + bypass + no-GUC→0 + verify + pg_policies + UPDATE/DELETE no-op + WITH CHECK + no-leak + app-cannot-self-grant** | `test_rls` + `test_rls_integration`. |

**Migração 004 sobre BD semeada (output real `mig004_seed`, Python3.12, role migrator):**
```
alembic upgrade 003_tenant_id   -> 3 migrations ran
INSERT ... ('A','tenant-a'),('B','tenant-b'); seeded count=2
alembic upgrade head            Running upgrade 003_tenant_id -> 004_rls
pg_policies tenant_isolation    chunks contradictions document_versions documents (4)
data intact                     count=2; tenants tenant-a,tenant-b
alembic downgrade -1            Running downgrade 004_rls -> 003_tenant_id; policies=0; data intact count=2
alembic upgrade head            Running upgrade 003_tenant_id -> 004_rls
```

**Gate Python 3.12.16 (real):** `ruff`✅ · `mypy --strict` 41✅ · **`-m not integration --cov` 440 passed cov73.38%**✅ · `-m integration`(app) **11+1**✅ · `bandit -ll` **0/0/0**✅ · `pip-audit --skip-editable`✅.

### Nota honesta extra (regressão encontrada)
- `make test` no meu branch: `make test` + `_dispose_shared_db_pool` + `make test-...`. `test_config` `test_default_settings` precisa env **limpa** (não passar `PALIMPSESTO_DATABASE_URL` a unit tests). asyncpg pool disposal por teste é a correção causa-raiz; nada pushed.

## 10. WP2 — security perimeter (2.1 CORS · 2.2 rate limiting · 2.7 pip-audit; branch `hardening/wp2-security-perimeter`)

Nada pushed; output real desta data; gate WP2 verde.

### WP2.1 CORS allowlist
- `PALIMPSESTO_CORS_ORIGINS` (lista); **`_validate_cors_config`**: `PALIMPSESTO_ENVIRONMENT=production` + `"*"` → **ValueError fail-fast**; `allow_credentials` só quando sem `*`; **dev retrocompatível `["*"]`**; prod profile sugere allowlist. `tests/test_cors.py` (4).
- Gate: `mypy --strict` 42 + `ruff` + `make test`.

### WP2.2 rate limiting (in-memory, config-gated, sem deps novas)
- `PALIMPSESTO_RATE_LIMIT_ENABLED` **default false** (retrocompatível; prod profile `true`); `PALIMPSESTO_RATE_LIMIT_REQUESTS=100`, `PALIMPSESTO_RATE_LIMIT_WINDOW_SECONDS=60`, `PALIMPSESTO_RATE_LIMIT_AUTH_REQUESTS=20`. 
- `RateLimitMiddleware` + `RateLimiter` sliding-window per client IP; **dois tiers**: geral + **mais estrito para requests sem credenciais** (`Authorization`/`X-API-Key` ausentes). **429 + `Retry-After`**; infra `/`,`/health` isentos. Ordem CORS outermost. `tests/test_rate_limit.py` (8).
- *honesto:* in-memory por-processo; **multi-worker precisa store partilhado (Redis)**; *nota:* não há endpoint `/login`/auth dedicado no app (auth=header em todas as rotas); "auth endpoints mais estritos" implementado como **tier estrito para requests não-autenticados** + todas as rotas já atrás de auth; `Retry-After` segundos.
- *honesto:* my app uses `asyncio` single loop; `RateLimiter` in-memory.

### WP2.7 pip-audit editável
- baseline gap `palipsesto editable` → **`pip-audit --skip-editable`**; CI já usava; **`make audit`**; CI WP1 também `pip-audit --skip-editable`. **não suprimir** vulnerabilidades reais; só salta o próprio pacote editável (não está no PyPI). Gate: `make audit` exit 0; nenhuma vuln. 
- `pip-audit` bare mostraria `palipsesto Dependency not found on PyPI` (não vuln).

### Gate WP2 (real, Python3.12/3.15, PG app-role)
`ruff`✅ · `mypy --strict` 42✅ · `make test` **452 passed**✅ · `make test-integration`(app) **11+1**✅ · `bandit -ll` **0/0/0**✅ · `make audit`/`pip-audit --skip-editable`✅.

## 11. WP-docs — documentação completa (documentation-only; nada pushed)

**Branch `docs/codebase-documentation`** (off `hardening/wp2-security-perimeter`). **Sem mudança de comportamento:** `scripts/check_docs_only.py` AST-equivalence (`documentation-only diff verified`; só `src/`/`tests/`/`alembic/`/`benchmark/`; docstrings + `*` metadados FastAPI `summary/description/responses/tags/examples` removidos; comments invisíveis). Nada inventado; findings→`FINDINGS.md`. 

**Phase1 tooling (pinned; pip-audit):** `docs` extra; **ruff pydocstyle D google**; **interrogate 100% src/ (308→100, was 84.1%)**; **pydoclint google** (`allow_init_docstring`, `check-return-types=false`, `check-style-mismatch=false`, `arg-type-hints-in-docstring=false`; `DOC301` conflito com D107 resolvido); **mkdocs strict + material + mermaid + mkdocstrings**; `scripts/gen_module_map.py`/`gen_config_docs.py`/`gen_openapi.py`/`check_docs_only.py`; `make docs*`; **CI `docs` job**; no `|| true`. 

**Phase2 docstrings** bottom-up (config→db→alembic→domain→auth→api→cli→scripts→Makefile→tests); **interrogate 100%**. 

**Phase3 `docs/` (PT-PT):** index/LIMITATIONS/architecture(C4+ERD+flows+state)/concepts/reference/guides/ops/adr/GLOSSARY/MODULE_MAP + `CONTRIBUTING` + `CHANGELOG` + `QUESTIONS` + `hardening/FINDINGS`. **Generated:** `reference/configuration.md` (36 `PALIMPSESTO_*`, from `config.py`, drift-fail), `docs/openapi.json`, `MODULE_MAP.md`. `mkdocs --strict` **0 warnings**. 

**Phase4 diagrams (13 mermaid, render-verified `@mermaid-js/mermaid-cli` 13/13):** C4 context/container/component; **ERD**; **sequences** ingest/`as_of`/`POST /ask`(nli_status+no_evidence)/`GET /diff`/auth+tenant; **state machines verified**: `version_status` (every state+transition+guard; **`revogada` never produced**; `_update_version_status`+`_close_previous`+`is_valid_at`; unverified marked), `nli_status`, **`contradiction_status` `VALID_TRANSITIONS`** (candidata→pendente→confirmada→resolvida/pendente; terminal; **409**; idempotent; `reopen`; `resolve_if_inactive`; note `PATCH` not `POST /review`), ingest pipeline; deployment; security layers. 

**Phase5 verify:** full gate Python3.12 (ruff/mypy strict42/test452/int11+1/bandit0/0/0/interrogate100/`mkdocs --strict`/drift/`pip-audit`); AST-no-code-change; **claim audit**: enums (`VersionStatus`4/`ContradictionStatus`6/`NLIStatus`ok+unavailable/`ChangeType`), routes↔`openapi.json`, `ENDPOINT_ROLES`16, migrations4, config36. `FINDINGS`/`QUESTIONS`. 

### Honest corrections & limits
- **`PATCH /contradictions/{id}` (editor)+`DELETE`(admin), não `POST /contradictions/{id}/review`.** (docs reais; finding.) 
- contradiction invalid transition **409**. `version_status=revogada` **não produzido**. `known_at`/N↔M **not implemented**. `nli_score` **não-calibrado**. `nli_status=unavailable`. **`_close_previous_*` `noqa`/`try-except` pré-existentes; `#type:ignore`×3 pré-existentes.** `check-return-types=false`. `docs/index.html` excluído. **NOT production ready;** `make test-cov`/`pip-audit`... ver LIMITATIONS. 

## 12. DA0 — pre-flight legal/técnico e infraestrutura de proveniência (branch atual, nada pushed)

**Pre-flight real (2026-12-05, `curl` com UA identificador):** rede disponível para `pt.wikipedia.org`, `dumps.wikimedia.org`, `eur-lex.europa.eu`, `huggingface.co`; `www.dr.dre.pt` não resolve, DRE correto é `diariodarepublica.pt`.
- `docs/data/SOURCES.md`: decisões **USAR** EUR-Lex (reutilização por Decisão 2011/833/EU; consolidados CC BY 4.0; robots `Crawl-delay: 10`) e Wikipédia PT (**só dumps** — robots desautoriza `/w/api.php` e `/api/`; CC BY-SA, não redistribuir); **NÃO USAR** DRE (robots = SPA sem termos), ASSIN/ASSIN2 (`license: unknown`, rótulos não mapeiam para contradição; ASSIN2 só pt-BR), PORTULAN sem verificação. Pendências em `docs/QUESTIONS.md` Q13–Q16.
- **Spec ausente:** o brief cita `PALIMPSESTO_LIMITATIONS_CLOSURE.md` e «§12» como ficheiros do repo; **não existem**. Regra real lida em `benchmark/annotation_guidelines.md` (10–20 docs, 100–200 perguntas, escritas por humano, 2.º anotador) → DA3 vai **parar** após construir o pipeline, sem substituir perguntas humanas (Q16).
- Implementado: `scripts/data/{client,manifest,pii,selection}.py` (UA identificador, 1 req/s, `Retry-After`, backoff com jitter, cache ETag/If-Modified-Since; validador de manifesto com 9 campos obrigatórios; PII com NIF-checksum/IBAN; seleção determinística por seed); `PALIMPSESTO_CONTACT` em `config.py` + docs geradas. `docs/data/SOURCES.md`.
- **Comandos e resultado real:** `python3 -m pytest tests/test_data_fetch.py -q` → **21 passed**; `ruff check src/ tests/ scripts/ benchmark/` → clean; `mypy --strict src/` → 42 ficheiros, 0 erros. Nada pushed.
- Risco residual: decisões legais dependem de confirmação humana (Q13–Q16); nenhum texto real ainda obtido nesta WP.

## 13. DA1 — fetchers, corpus real e ingestão pelo pipeline normal (nada pushed)

- **Janela real (2026-12-05):** EUR-Lex passou a servir **AWS WAF challenge** (202 + `challenge.js`) → `EurlexFetcher` **recusa** contornar (`SourceBlockedError`); registado em `SOURCES.md`/Q17. DRE é SPA sem termos verificáveis → não usado. Fonte real adotada: **dumps Wikipédia PT** (robots permite dumps; `/api/` e `/w/` desautorizados).
- Descarreguei **32,5 MiB** (`ptwiki-latest-pages-meta-history4.xml-p2851193p2880804.7z`, SHA-256 no manifesto) e processei 2,0 GiB de XML com streaming. `scripts/data/{fetchers/base,wikipedia_dump,eurlex,build_corpus,ingest_corpus}.py`.
- **Seleção semeada (seed 42):** 1 930 candidatos elegíveis → 15 selecionados → **14 documentos reais**, **90 versões**, estratificados (institucionais / estatísticas eleitorais e olímpicas / taxonomia), 1 excluído por PII (`docs/data/EXCLUDED.md`). `data/manifest.yaml` validado (9 campos obrigatórios, SHA-256, CC BY-SA, atribuição, variante `pt-pt`).
- **Ingestão real pelo pipeline normal** (`IngestionPipeline`, tenant `benchmark`, `PALIMPSESTO_ENVIRONMENT=development`, Alembic `004_rls`): **90/90 versões ingeridas, 90/90 hashes verificados, 16 documentos, 86 versões distintas, 270 chunks** (alguns hashes duplicados colapsados pelo pipeline). Comando: `PALIMPSESTO_ENVIRONMENT=development python3 -m scripts.data.ingest_corpus --root . --tenant benchmark`.
- **Testes:** `pytest tests/test_wikipedia_fetch.py tests/test_data_fetch.py` → 27 passed (após correção); `ruff check scripts/data` clean. Nada pushed.
- Risco residual: filtro de variante PT-PT é heurístico (alguns artigos sobre temas estrangeiros, mas escritos em pt.wikipedia); EUR-Lex/DRE/ASSIN bloqueados por decisão legal (Q13–Q17). Nenhum texto real commitado (`data/` gitignored).

## 14. DA2 — miner independente e candidatos estratificados (nada pushed)

- Miner `scripts/data/miner.py` usa **`difflib` e regras transparentes**; **não importa** `palimpsesto.temporal.align`, `llm.nli` nem `contradictions` (teste AST de leakage). Tipos: numeric/date/negation/modality/entity/addition/deletion/rewording/cosmetic/unrelated (controlos negativos entre secções/doc不同).
- Corpo real: 90 versões → pares adjacentes + não-adjacentes → **pool 533** → amostra estratificada com seed 42: **160 candidatos** (`data/candidates/contradictions.draft.yaml`); estratos: numeric 36, entity 23, cosmetic 17, rewording 32, unrelated 20, addition 18, deletion 9, negation 4, date 1. ~64 itens de mudança semântica (perto do alvo 60–80); nenhum rótulo inventado como verificado.
- Todos os itens: `label_source: auto_proposed`, `verified: false`, `annotator: null`, `evidence` com revisões antigas/novas, edit summary e permalink. **Nunca** escrito em `contradiction_gold.yaml`.
- **Comandos:** `python3 -m scripts.data.build_candidates --root . --target 160 --seed 42`; `pytest tests/test_miner.py` → 13 passed; verificação YAML: 160/160 com proveniência e 0 `human_verified`. `ruff check scripts/data` clean. Nada pushed.
- Risco residual: regime de mudança real tem poucos `date_change`/`modality_change`; controlos `unrelated` são pares entre documentos (não provam contradição). Humano precisa rever no DA5.

## 15. DA3 — benchmark construído (gold lido mecanicamente) e PARAGEM humana (nada pushed)

- **Li §12 primeiro:** `benchmark/annotation_guidelines.md` exige perguntas **escritas/verificadas por humano**, 2.º anotador e concordância. Por isso o pipeline **para no draft**: `data/benchmark/questions.draft.yaml`, **nunca** `questions.yaml`.
- `scripts/data/build_questions.py`: templates PT-PT `value_at` / `changed_between` / `first_version_with` / `no_evidence`; gold lido **mecanicamente** de versões reais, com `answer_span` (revision_id + offsets) verificado por reconstrução do texto normalizado; `label_source: constructed`, `answerable`, `paraphrased: false`, `synthetic: false`. Seed 42.
- **Resultado real:** 256 gerados → **150 escritos** (88 `value_at`, 45 `changed_between`, 9 `no_evidence`, 8 `first_version_with`); 14 documentos reais; todos os spans answerable reconstruem o gold; nenhum `questions.yaml` criado.
- **Comandos:** `python3 -m scripts.data.build_questions --root . --target 150 --seed 42`; `pytest tests/test_constructed_questions.py` → 2 passed; `ruff check scripts/data` clean. Nada pushed.
- **PARAGEM (não feita por mim, honestamente):** revisão humana de naturalidade/correção PT-PT das perguntas e dos `no_evidence`, depois renomear para `questions.yaml` só após verificação. Até lá, **não conta** para B8 (é `constructed`, não `human_verified`).

## 16. DA4 — validação externa (proxy) com recusa de dados sem licença (nada pushed)

- `scripts/data/eval_external_nli.py`: banner **«EXTERNAL VALIDATION — NOT B8 — domain/label mismatch»**; mapeamento ASSIN explícito e **perda reconhecida** (`none→neutral`, `entailment→entailment`, `paraphrase→entailment`): **não mede contradição**. Bootstrap 95% CI, matriz de confusão, taxa de abstain, limiar treinado **só em DEV** (`validation`), `threshold_source=external_proxy`, `calibrated=proxy`, **nunca** `calibrated=true`. Persistência em `eval_runs` com dataset hash, split, mapping e git SHA.
- **Decisão legal:** ASSIN/ASSIN2 (`license: unknown`) recusados por `check_licence` — nenhum dado real de validação externa inventado. PORTULAN também não verificado (Q15).
- **Comando real:** `make eval-external-nli` (stand-in **SINTÉTICO** `tests/fixtures/eval_synthetic.jsonl`, `--synthetic`) → banner impresso, n_test=3, n_dev=1, git_sha real, persistido em `eval_runs` (consulta psql confirmou linha). `pytest tests/test_external_nli.py` → 5 passed; `ruff check` clean. Nada pushed.
- **PARAGEM:** sem dataset humano rotulado com **licença verificada**, a secção de validação externa de `docs/eval/RESULTS.md` fica vazia com o motivo. O stand-in sintético **não é** validação externa.

## 17. DA5 — CLI de anotação humana (nada pushed; nenhuma revisão humana feita por mim)

- `scripts/data/annotate.py` + `make annotate-contradictions` (exige `ANNOTATOR=<id humano>`): state JSON resumable/autosave, ordem embaralhada com seed, **blind mode** (`--blind` esconde o rótulo proposto), undo, `c/e/n/s/q`.
- **Gates honestos:** `apply_review` rejeita `llm:*`/id vazio; `write_gold` escreve **só** itens revistos por humano com `label_source: human_verified`, `annotator`, `date`; recusa path de draft e recusa escrever ficheiro vazio. κ (`kappa_humans`) calculado apenas sobre sobreposição de **dois perfis humanos**; sem segundo humano devolve `None` → relatório diz «agreeement not measurable».
- `progress()` imprime contagem real vs gate ≥40, equilíbrio de classes e **estimativa** rotulada como tal (~30 s/item).
- **Verificação real:** `pytest tests/test_annotate.py` → 9 passed; export com 0 revisões → recusa explícita (sem ficheiro vazio); `benchmark/eval_contradictions.py benchmark/data/contradiction_gold.yaml` (0 pares) → `blocked: true`, "NOT inventing data". `ruff check` clean. Nada pushed.
- **Estado real: 0/40 human_verified.** Nenhum rótulo humano foi criado por mim.

## 18. DA6 — datasheet, resultados, limitações, CI e gate completo

- `docs/data/DATASHEET.md` (PT-PT): fontes, licenças, seleção/estratos/seeds, PII, vieses, uso e **o que não suporta afirmar**; `docs/eval/RESULTS.md` com secções separadas B8 (`0/40`), `constructed` (150), `external` (0 datasets licenciados + stand-in sintético), todas com proveniência; `docs/limitations.yaml` **novo** (L8/L9 `human_blocked`, nunca `eliminated`); `docs/LIMITATIONS.md` atualizado; `.github/workflows/ci.yml` inclui `scripts/` no ruff e job `data-gates` (testes sem rede; nenhum `|| true`).
- **Gate real (Python 3.15.2 local; docs Python 3.12.16 via mise):**
  - `ruff check src/ tests/ benchmark/ scripts/` ✅
  - `mypy --strict src/` ✅ 42 ficheiros, 0 erros
  - `make test`: **508 passed**, 12 deselected ✅
  - Integração (após recriar schema como `migrator` e revogar `rls_bypass` de `app` — estado do ambiente, **não** alteração de código): **11 passed, 1 skipped** ✅
  - `bandit -r src/ -ll -q` ✅ 0 achados; `pip-audit --skip-editable` ✅ 0 vulnerabilidades
  - `pytest` data-layer (56 testes) ✅; `make eval-external-nli` ✅ banner + persistência
  - `make docs-check` (3.12.16): ruff/mypy/interrogate (0 violações)/pydoclint/`mkdocs --strict`/drift ✅ após regenerar `docs/reference/configuration.md` com a mesma versão pinned.
- **Correção de ambiente (não código):** BD local fora do estado CI (dono do schema + `app` em `rls_bypass`) causou 6 falhas de RLS; reprovisionado como CI → verde. Nenhum check foi enfraquecido.
- **Nada pushed.** Veredito final: **HUMAN-BLOCKED, 0/40 human_verified**.

## 19. Fecho DA0–DA6 (gate final real, nada pushed)

- **Gate final:** `ruff check src/ tests/ benchmark/ scripts/` ✅ · `mypy --strict src/` ✅ 42 ficheiros · `pytest -m 'not integration'` **509 passed, 12 deselected** ✅ · `pytest -m integration` (app role, RLS real) **11 passed, 1 skipped** ✅ · `bandit -r src/ -ll -q` ✅ · `pip-audit --skip-editable` ✅ 0 vulns · `make docs-check` (py3.12.16) ✅.
- **Reprodutibilidade:** `make data-fetch` → `{"verified": 90, "drift": 0, "missing": 0, "status": "no-op"}`; teste de drift/missing incluído. Ingestão reexecutada após reset da BD → 90/90 hashes verificados, **14 docs / 84 versões / 263 chunks** no tenant `benchmark` (contagens corrigidas para SQL com tenant explícito; RLS GUC é transacional).
- **Estado final dos dados:** corpus 14 docs/90 versões (Wikipédia PT, CC BY-SA, 1 excluído por PII); 160 candidatos `auto_proposed`; 150 perguntas `constructed`; 0 `human_verified`; 0 datasets externos licenciados (stand-in sintético 1 run em `eval_runs`).
- **Veredito: B8 / Fase 4 — HUMAN-BLOCKED, 0/40.** Próximos passos humanos: rever candidatos com `make annotate-contradictions ANNOTATOR=<id>` até ≥40; 2.º humano para κ; spot-check das 150 perguntas; confirmar licenças em `QUESTIONS.md` Q13–Q17. Nada pushed; PR só após aprovação.

## 20. LS1–LS6 — Silver standard LLM (interino, NOT B8)

- **Modelos:** `ollama list` → só `qwen2.5:0.5b` + `bge-m3`; o maintainer autorizou `ollama pull qwen2.5:7b` (digest `845dbda0ea48`). `qwen2.5:0.5b` é smoke/pilot apenas. **Uma** família de modelo disponível → 2 configurações de prompt + self-consistency k=3; **não model-independent** (declarado em todos os relatórios). Anotador ≠ NLI em teste (guarda de circularidade testada).
- **Pipeline:** `scripts/eval/silver/{annotator,aggregate,controls,schema,cache,policy,run_silver,eval_silver,annotate_sample,review_questions}.py`. Prompt delimita dados inertes, é cego a `proposed_label`/`change_type`/NLI, valida schema JSON (`format` do Ollama + `seed`), verifica citação exata (senão `unclear`), cache content-addressed (digest do modelo + hash do prompt + guidelines + temp + seed + sample + item), orçamento de chamadas rígido, retries limitados.
- **Controlos pré-commitados (limiar 0.75 fixado antes do run):** PA_direct 0.7559 · PB_guidelines 0.8346 · n=127 → gate passou. Pilot (n=6, `run_type: pilot`) separado e **nunca** misturado no dataset.
- **Run real:** 160 itens → **54 `llm_silver` (33.75%)**, **106 `needs_human` (66.25%)**; 675 chamadas reais; cache 683 hits. **0 contradições silver** (todas entailment) → recall de contradição **não mensurável**; o 7B não deteta mudanças enterradas em parágrafos longos. `data/silver/contradictions.silver.yaml` + manifesto.
- **Silver eval (NLI real, dev/test determinístico, limiar só em dev):** n=54 (27/27), limiar 0.05, dev_f1 0.0, P/R/F1 = **null** (sem positivos), TN=27, abstain 0.0, `threshold_source=silver_proxy`, `calibrated=proxy`; persistido em `eval_runs`.
- **Constructed eval (NOT B8):** após corrigir 2 bugs reais de retrieval (CAST do bind `:query_embedding`; knobs `0` tratados como default), BM25-only `--alpha 0 --min-score 0`: `answer_in_context` **0.9248** [0.8797, 0.9624] (n=133); `value_at` 0.9318, `changed_between` 0.9111, `first_version_with` version-recall 0.875, `no_evidence` correct-absence 1.0 (n=9; retrieval devolveu resultados em todos os 9 → ausência não trivial).
- **Humano:** `data/silver/annotate_sample.draft.yaml` (40 cegos), `docs/eval/HUMAN_VALIDATION.md`. **0/40 revistos.**
- **Gate:** `ruff` ✅ · `mypy --strict` 42 ✅ · `pytest -m 'not integration'` **538 passed** ✅ · `pytest -m integration` **11 passed, 1 skipped** ✅ · `bandit -ll` ✅ · `pip-audit` ✅.
- **B8 / Fase 4: HUMAN-BLOCKED (0/40 human_verified)**; o silver **não** conta para B8 e o gate não foi alterado.

### LS5 (review PT-PT das 150 perguntas construídas)
- Modelo `qwen2.5:7b`, 150 chamadas: **149/150 flagged** (issues: `ambiguous` 148, `answer_leakage` 119, `pt_pt` 4, `awkward` 2, `br_ism` 1). `answer_leakage` é real por construção (os templates citam o trecho que contém a resposta). É revisão **LLM**, possível over-flagging, **não humana**; sugestões guardadas em `data/silver/questions.review.yaml` (gitignored) e **não aplicadas**; nenhum `gold_answer`/span alterado.
- Consequência honesta: as perguntas construídas **não estão prontas**; precisam de reescrita/verificação humana (§12).

## 21. Ops hardening batch 1 (branch `feat/production-hardening`, nada pushed)

- **Readiness:** `GET /ready` → 200 `{"status":"ready"}` quando a BD responde, **503** caso contrário (probes k8s); `/health` deixou de expor `str(e)` (só log). Testes de 200/503 sem vazar detalhe.
- **Logging estruturado:** `palimpsesto/log_config.py` (`JsonFormatter`, `configure_logging` idempotente); `PALIMPSESTO_LOG_FORMAT=text|json` (default `text`, retrocompatível). O formatter define `record.message` (paridade com `logging.Formatter`).
- **Reliability Ollama:** `_post_with_retries` (jitter exponencial, honra `Retry-After` até 30 s, retry só em transporte/429/5xx), `PALIMPSESTO_OLLAMA_TIMEOUT/MAX_RETRIES/RETRY_BACKOFF`. 4 testes respx: sucesso após 503, 400 sem retry, esgotamento (3 tentativas), `Retry-After`.
- **Drift ORM↔migrações:** `signals` passou a `JSON().with_variant(JSONB, "postgresql")`; migração **`005_timestamps_not_null`** (backfill + NOT NULL em `documents.created_at/updated_at`, `document_versions.ingested_at`, `contradictions.created_at/updated_at`, `eval_runs.created_at`). `alembic/env.py` exclui do autogenerate apenas índices (geridos por migrações) e `chunks.tsv` (trigger). **`alembic check` → "No new upgrade operations detected"** e passa a correr em CI.
- **Secret scan:** `scripts/check_secrets.py` (padrões: chaves privadas, AWS, GitHub, Slack, Google, JWT), testado com positivos/negativos sintéticos, no CI; repo real → **clean**.
- **Gate real (pós-mudanças):** `ruff` ✅ · `mypy --strict` **43 ficheiros** ✅ · `pytest -m 'not integration'` **554 passed** ✅ · `pytest -m integration` **11 passed, 1 skipped** ✅ · `bandit -ll` ✅ · `pip-audit` ✅ · `make docs-check` (3.12.16) ✅ · `alembic check` ✅.

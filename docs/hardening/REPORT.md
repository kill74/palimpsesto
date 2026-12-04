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

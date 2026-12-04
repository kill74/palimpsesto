# ADR-0001 — Autenticação, RBAC e isolamento multi-tenant (camada 3: PostgreSQL RLS)

- **Estado:** aceite · **Data:** 2026-12-04 · **WP:** WP1 (Production Hardening)
- **Branch:** `hardening/wp1-auth-tenancy` · **Idioma:** PT-PT (código/comentários/commits em inglês)

## Contexto

O v0.1.x era **single-tenant sem auth** (só `PALIMPSESTO_REQUIRE_AUTH` opcional + API-key, sem RBAC nem isolamento de tenant). O brief de hardening exige defesa em profundidade, retrocompatível por omissão e **fail-closed**, sem regressão de segurança e com gate verificável. Os dados já tinham um schema multi-tenant a acrescentar (migrações Alembic 001/002 existentes; 003 tenant; nunca editar 001/002).

## Decisões

### Autenticação (`auth_mode` + `Principal`, C1/C2)

- `PALIMPSESTO_AUTH_MODE = none | api_key | oidc`, default `none` (**retrocompatível**); `PALIMPSESTO_REQUIRE_AUTH=true` legado mapeia para `api_key`; `PALIMPSESTO_ENVIRONMENT=production` recusa `none`, exige `api_key` em `api_key`, exige issuer/audience/JWKS em `oidc`, recusa chave vazia (`fail_fast_if_insecure_production`, fail-fast).
- `Principal(tenant_id, roles, scopes, subject)`; `Role` `admin>editor>reader`; **papéis desconhecidos nunca concedem**; OIDC valida **assinatura + `iss` + `aud` + `exp` + `nbf`**, **allow-list de algoritmos** (`PALIMPSESTO_OIDC_ALGORITHMS`, default `RS256/384/512`, `ES256`; **`none` nunca aceite**, `alg=HS*`/chave-simétrica rejeitada — `pyjwt[crypto]>=2.13.0` por GHSA alg-binding); tenant/roles/scopes lidos de claims configuráveis; **tenant obrigatório** (`oidc_tenant_claim`, default `tenant_id`); **401 genérico `unauthorized`** (detalhe só em log, nunca a chave/token); `WWW-Authenticate: Bearer`.
- **JWKS:** cache TTL (`PALIMPSESTO_OIDC_JWKS_CACHE_TTL`=600s), refresh em `kid` desconhecido **com rate-limit**, **serve-stale** em falha de rede; `reset_jwks_caches()`. JWKS via `httpx` async; (evolução documentada: hoje síncrono bloqueante no event loop — nota de risco, não bug novo).

### RBAC fail-closed (C5)

- `src/palimpsesto/api/rbac.py`: `ENDPOINT_ROLES` **explícito para todas as 16 operações API**; `enforce_endpoint_role` como dependência router-level (`app.include_router(..., dependencies=[Depends(enforce_endpoint_role)])`), **corre antes** das route deps e da validação de corpo → 403-before-422; **fail-closed**: endpoint não registado → 403 mesmo para `admin`; `scope["route"]` ausente → 403; **HEAD→GET**; só `/` e `/health` fora do registry; `POST /contradictions/{id}/review` = `admin`, restantes `reader`/`editor`. `auth_context` corre antes → `request.state.principal` disponível para `get_db`.

### Isolamento multi-tenant — 3 camadas (C3/C4 + 004_rls)

Schema (migração **003**, never edit 001/002): `tenant_id NOT NULL server_default 'default'` nas 4 tabelas, backfill de filhos pelo pai, índices `idx_*_tenant_id`, único `(tenant_id, title)`, **`eval_runs` global**. Default `PALIMPSESTO_DEFAULT_TENANT=default`; `BigIntId = BigInteger().with_variant(Integer, "sqlite")`.

1. **Camada 1 — ORM:** `Session` `do_orm_execute` injecta `with_loader_criteria(tenant_id == :tenant, include_aliases=True)` em todo o SELECT; tenant em `session.info["tenant_id"]`; sessões **sem tenant = unscoped** (só testes herméticos); `get_db` resolve `request.state.principal` → `tenant_id`.
2. **Camada 2 — escritas + SQL raw:** `before_flush` preenche `tenant_id` nos inserts; **SQL raw** (`retrieval/temporal.py`, `contradictions/candidates.py`) exige cláusula estática `AND <alias>.tenant_id = COALESCE(:tenant_id, <alias>.tenant_id)` + `raw_tenant_params(session)`, nunca interpolação; `:tenant_id=NULL` = no-op; **static guard test**. COALESCE porque `(:t IS NULL OR ...)` → `AmbiguousParameterError` em Postgres e **f-string interpolada disparou bandit B608** (Medium); NULL-final funciona em SQLite+PG.
3. **Camada 3 — PostgreSQL row-level security (migração 004_rls):** ver abaixo.

### RLS — avaliado com EXPLAIN real; **implementado** porque os planos se mantêm

**Pergunta do brief:** com pgvector/ivfflat, o predicado de tenant quebra os planos (índice KNN, BM25 GIN, híbrido)? **Medição real** (PostgreSQL 16 + pgvector **0.8.7**, `EXPLAIN (ANALYZE, BUFFERS)`, BD sintética de **50.000 chunks / 2 tenants**, `REINDEX` + `ANALYZE`, `lists=1000`, `probes=1`, queries **idênticas às do `TemporalRetriever`** `temporal.py`: `ts_rank(c.tsv, to_tsquery('portuguese',...))` + `c.tsv @@ ...`, `ORDER BY c.embedding <=> ... LIMIT`, híbrido `* alpha + ... * (1-alpha)`).

**Configuração de produção simulada:** role **não-superuser** + RLS ativo + `app.tenant_id='tenant-a'` ("modo c"), vs baseline superuser sem RLS ("modo a").

| Query | baseline (a) | produção-like (c) | Plano (c) |
|---|---|---|---|
| **Q1 BM25** `version_id + tsv @@`, top-N | Seq Scan ~19.3→9.6 ms (sem RLS, com/sem tenant) | **Seq Scan ~19.6 ms** + qual RLS + `Rows Removed` | seq scan (seletividade 10% → GIN não compensa; GIN existe `idx_chunks_tsv`); **filtro tenant aplicado como qual** |
| **Q2 KNN vector** `ORDER BY embedding <=>`, LIMIT 10 | **Index Scan `idx_chunks_embedding`** ~3.4→11.0 ms (sem RLS) | **Index Scan `idx_chunks_embedding` ~12.8–17.8 ms** + `Filter` tenant + `Rows Removed by Filter` ~11–13; rows=10 | **ivfflat mantém; tenant = post-scan filter**; estável entre execuções |
| **Q3 híbrido** score combinado, LIMIT 10 | Seq Scan (~80→208 ms, sem RLS) | **Seq Scan ~188 ms** + qual RLS | seq scan sempre (score expressão composta; ORDER BY não indexável); filtro tenant como qual |

**Descobertas honestas (medição):**

- **Modo (b):** role não-superuser + RLS ativo + GUC **sem valor** → para **Q2** o planner prefere **Seq Scan** (não consegue provar `NULLIF(current_setting(...)) IS NULL` no momento do plano, com filtro RLS adicional). **Em produção o GUC é sempre definido por `Database.session()`, logo modo (c)**; recomenda-se confirmar em sistemas reais. (Q1/Q3 já eram seq scan.)
- **GUC '' vs NULL:** após reset de `SET LOCAL`, `current_setting('app.tenant_id', true)` numa conexão pooled devolve **`''`, não NULL** → política usa `NULLIF(current_setting('app.tenant_id', true), '') IS NULL`.
- **Dados sintéticos degenerados:** 50k embeddings **idênticos** (subquery Postgres não-correlacionada avaliada 1×) colapsam k-means ivfflat → listas vazias → `probes=1` pode devolver **0 linhas** no KNN; `SET ivfflat.probes=100` ou vetores reais resolve. Apanhado antes de concluir. `NULLIF` e **listas balanceadas** pressupostas em produção (embeddings de modelos reais são únicos).
- **`SET LOCAL` + pooling:** LOCAL reverte no fim da transação; `set_config` re-definido a cada `Database.session`. `SET ROLE` é session-level (não RLS relevante em produção).

**Como o RLS foi implementado (004_rls, downgrade limpo, nunca toca 001/002/003):**

- `ENABLE ROW LEVEL SECURITY` + **`FORCE ROW LEVEL SECURITY`** nas 4 tabelas; **política única `tenant_isolation`** (permissiva): `NULLIF(current_setting('app.tenant_id', true), '') IS NULL OR tenant_id = current_setting('app.tenant_id', true)`. Sem GUC → no-op (retrocompatível: alembic, psql, CLI, testes herméticos, `eval_runs`); com GUC → só linhas do tenant (`USING` para SELECT/UPDATE/DELETE; `WITH CHECK` herdado para INSERT bloqueia cross-tenant). `FORCE` porque a app conecta como **dono da tabela**. **RLS só vincula roles não-superuser e sem `BYPASSRLS`.**
- `Database.session()` (só Postgres): `SELECT set_config('app.tenant_id', :tenant, true)` (**LOCAL**, parâmetro ligado, nunca interpolado); `set_config` escolhido porque `SET LOCAL k = :v` não aceita bind params. SQLite ignorado. **Aditivo às camadas 1+2**, não as substitui; **só PostgreSQL**; hermetic SQLite inalterado.
- `PALIMPSESTO_REQUIRE_RLS` (default **false**): `verify_rls_binding` no `lifespan` — **fail-fast** se `rolsuper OR rolbypassrls`, ou se faltar `tenant_isolation` nalguma tabela tenant (não loga-e-continua); exige PostgreSQL. **Produção recomendada `true`.**
- Verificação: `tests/test_rls_integration.py` contra Postgres real — sem cláusula de tenant em SQL raw: só tenant visível; `pg_policies`+`relforcerowsecurity`; GUC só-transacional sem resíduo; **UPDATE/DELETE cross-tenant no-op**; **INSERT mismatch rejeitado (WITH CHECK)**; `verify_rls_binding` passa/falha; `tests/test_rls.py` unitário (GUC LOCAL + parâmetros, dialeto, `verify`, config). **docker/CI `POSTGRES_USER` é superuser** → teste usa role probe não-superuser (`SET ROLE`); em produção a app conecta diretamente como não-superuser. **Achado:** `palipsesto` no `docker-compose` é superuser → RLS **inerte no dev**; doc + `require_rls`.

### Porquê não só camadas 1+2?

Camadas 1+2 cobrem tudo o que a app faz; RLS é **defesa em profundidade** contra SQL raw sem filtro, bugs futuros, extensões. O brief condiciona RLS aos planos; **planos mantêm-se (KNN/ivfflat preservado)**. Custo: 1 `set_config`/transação + avaliação de política/linha (`current_setting` cacheado); **exige role não-superuser em produção** (trade-off explícito, fail-fast).

### Não escolhido

- **Só app-layer** (camadas1+2): já presente; insuficiente como única barreira em produção.
- **RLS com política estrita `current_setting IS NULL → deny`:** partiria todos os callers sem GUC (alembic/CLI/psql); optou-se no-op.
- **Não-`FORCE`:** não protege dono da tabela (a app). **Superuser + RLS:** inerte.
- **`SET LOCAL` por `set_config` vs SQL `SET LOCAL`:** precisa de bind param.
- **Separar role app/migration + probe role no compose/CI:** avaliado; optou-se backwards-compat + `require_rls` fail-fast + teste com probe (não-superuser) em vez de mudar topologia de roles no WP1.

## Consequências

**Positivo:** fail-closed authN/Z; tenant em 3 camadas; RLS verificado em PG real; produção protegida por flag; evidência medida. **Negativo/limitações:** GUC re-definido por sessão; **após `commit()` a meio-sessão a LOCAL reseta → RLS no-op nesse intervalo** (camadas1+2 continuam; app não faz mid-session commit); **produção exige role não-superuser + 004 aplicada + `require_rls`**; RLS não filtra `eval_runs` (global, sem tenant); SQLite sem RLS; Q1/Q3 seq scan; KNN recall ivfflat a afinar (`probes`, `lists`, HNSW) — fora do WP1; JWKS síncrono nota; **não testado contra IdP real** (respx/mocks; humano §4 secrets/IdP); **prova de restauro/RLS em produção real = humano §4**.

## Referências

- Código: `api/auth.py`, `api/rbac.py`, `api/main.py`, `config.py`, `db/session.py`, `db/models.py`, `retrieval/temporal.py`, `contradictions/candidates.py`, `alembic/versions/003_tenant_id.py`, `alembic/versions/004_rls.py`.
- Testes: `test_auth_oidc`, `test_rbac`, `test_authz_matrix`, `test_tenant_scoping`, `test_rls`, `test_rls_integration`, `test_config`, `test_tenant_scoping` static guard; migration up/down (003/004) verificada.
- `docs/hardening/BASELINE.md`, `docs/hardening/REPORT.md`. Gate: `make lint`, `mypy --strict`, `make test`, `make test-integration`, `bandit -ll`, `pip-audit`, cov.

# Modelo de segurança

> Fonte: `api/auth.py`, `api/rbac.py`, `api/ratelimit.py`, `api/main.py`, `config.py`, `db/session.py`, `alembic/versions/003+004`, `docs/adr/0001`, `docs/hardening/REPORT.md`. **Não pronto para produção;** ver LIMITATIONS.

## Authentication (WP1)

`PALIMPSESTO_AUTH_MODE=none|api_key|oidc` (default `none`; **produção proíbe `none`**, fail-fast). `require_auth` legado→`api_key`. 
- `api_key` `PALIMPSESTO_API_KEY`.
- `oidc`: JWT contra **JWKS**; `iss`+`aud`+`exp`+`nbf`; **allow-list alg (`none` nunca; `HS*` rejeitado)**; `pyjwt[crypto]>=2.13.0`; JWKS TTL+refresh rate-limited+serve-stale; **tenant obrigatório**; `oidc_tenant_claim`,`oidc_roles_claim`,`oidc_scopes_claim`. 
- **401 genérico `unauthorized`**; `WWW-Authenticate`; segredos nunca em logs (testes). 
- `Principal(tenant_id,roles,scopes,subject)`; roles `admin>editor>reader`; **desconhecidos nunca concedem**.

## Authorization RBAC fail-closed (WP1)

`ENDPOINT_ROLES` **16 ops** + `enforce_endpoint_role` router-level (antes de route deps/validação; 403-before-422); não registado→403; `scope["route"]` ausente→403; HEAD→GET; infra `/`,`/health` fora. **`PATCH /contradictions/{id}`=editor; `DELETE /contradictions/{id}`=admin**; `POST /documents*`=editor; `DELETE /documents`=admin. `reader` lê. (Ver `docs/hardening/FINDINGS.md` desvio `PATCH` vs `POST /review`.)

## Isolamento multi-tenant — 3 camadas

1. **ORM** `with_loader_criteria(tenant_id)` + `do_orm_execute`; `before_flush` fill; `get_db`→principal. 
2. **Raw-SQL** `AND alias.tenant_id = COALESCE(:tenant_id, alias.tenant_id)` + `raw_tenant_params`; nunca interpolar; static guard; B608. 
3. **PostgreSQL RLS** `004_rls` `tenant_isolation` `tenant_id::text=NULLIF(current_setting('app.tenant_id',true),'')` + `OR pg_has_role(current_user,'rls_bypass','MEMBER')` +`EXISTS`; **fail-closed (vazio→0)**; `FORCE`; `app.tenant_id` LOCAL `set_config`; `verify_rls_binding` + `PALIMPSESTO_REQUIRE_RLS`. 
- **role `app` não-superuser `NOBYPASSRLS`; `migrator` separado `rls_bypass`;** superuser → RLS inerte (+fail-fast). **`eval_runs` global.** `app.tenant_id` é scope app-managed (não fronteira contra app comprometida); bypass não-GUC. SQLite sem RLS (layers1+2).

## Security layers (pedido)

```mermaid
flowchart TB
  req[request] --> cors[CORS allowlist] --> rl[Rate limit 429+Retry-After] --> auth[auth_context 401] --> rbac[RBAC 403 fail-closed] --> t1[1 ORM tenant filter] --> t2[2 raw SQL COALESCE] --> t3[3 PostgreSQL RLS app.tenant_id] --> db[(PG app role non-superuser)]
```

## WP2 hardening

- **CORS**: `PALIMPSESTO_CORS_ORIGINS`; prod proíbe `*`; credentials só sem `*`. 
- **Rate limiting** `PALIMPSESTO_RATE_LIMIT_*`; `RateLimitMiddleware`; in-memory; `/`,`/health` isentos; **429+Retry-After**; tier estrito não-autenticado; prod on; `Redis` multi-worker nota. 
- **pip-audit `--skip-editable`**; `make audit`. 
- produção fail-fast; `.env`/segredos não comitados; `PALIMPSESTO_*`.

## Prompt-injection / inputs

Documentos delimitados como dados, nunca instruções; LLM sem tools; não pode anular NLI/grounding; `tsquery` sanitização; **path-traversal** `POST /documents/{id}/versions` resolve + dentro de data dir; numeric grounding; bounded NLI caches; `mypy --strict`; `bandit -ll`. 

## Threat notes / não verificado

não testado IdP real; RLS prod real humano; restauro humano; secrets/IdP/GDPR humano; `known_at` n/a; ver `docs/hardening/REPORT.md`. 

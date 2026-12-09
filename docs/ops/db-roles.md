# Roles de BD de produção + RLS (gate `prod_db_role`)

> Estado: **NOT_VERIFIED** até correr contra a BD de produção.

## Pré-requisitos
- PostgreSQL com `pgvector` e as migrações aplicadas (`alembic upgrade head`).
- Role de aplicação **não-superuser** e **NOBYPASSRLS** (ver `deploy/db/roles.sql`).
- `PALIMPSESTO_REQUIRE_RLS=true`.

## Comandos
```bash
export PALIMPSESTO_DATABASE_URL='postgresql+asyncpg://app:<secret>@<host>:5432/palimpsesto'
export PALIMPSESTO_REQUIRE_RLS=true
make verify-db-role
```

## O que o comando prova
- a role não é superuser nem tem `BYPASSRLS`;
- não é membro de `rls_bypass`;
- todas as tabelas com `tenant_id` têm RLS activo **e FORCE**;
- uma sonda com `app.tenant_id` fictício devolve 0 linhas.

`PASS` só com todas as verificações. Um alvo inacessível é `FAIL`, nunca `NOT_VERIFIED`.

## Evidência a guardar
Saída de `make verify-db-role` (sem URL/credenciais) em `docs/hardening/`.

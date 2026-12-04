# Migrações Alembic

> `alembic/versions/`. **Alembic only; nunca editar 001/002; novas a partir de 003; working `downgrade()`.** migrator não-superuser + `rls_bypass`. up+down+up testado. 

| rev | título | touches | reversível |
|---|---|---|---|
| `001_initial_schema` | schema inicial + pgvector `CREATE EXTENSION` + `tsv` + GIN + ivfflat + índices + `eval_runs` | todas | downgrade |
| `002_contradictions_phase3` | contradições Fase3 | `contradictions` | downgrade |
| `003_tenant_id` | `tenant_id NOT NULL server_default 'default'` + backfill + `idx_*_tenant_id` + `UNIQUE(tenant_id,title)` | 4 tables | downgrade (dados tenant perdidos no schema-rollback; dados intactos) |
| `004_rls` | `ENABLE`+`FORCE RLS` + `tenant_isolation` `NULLIF`+`rls_bypass` `pg_has_role` +`EXISTS` | 4 tables | downgrade `DROP POLICY`+`NO FORCE`+`DISABLE`; dados intactos |

`alembic upgrade head`; `DATABASE_URL` (migrator). `env.py` audit `role`/`rls_bypass_member`; **audit micro-txn committed**; `CREATE EXTENSION IF NOT EXISTS` no-op não-superuser. `eval_runs` global. Guides `adding-a-migration.md`. 

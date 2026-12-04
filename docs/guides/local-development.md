# Desenvolvimento local

- **Python 3.12/3.13.** `.[dev,docs]`. 
- **Postgres 16 + pgvector** compose; **roles separados**: bootstrap superuser; **`migrator`** (não-superuser, `rls_bypass`, dono, `GRANT CREATE`, `ALTER DEFAULT PRIVILEGES`); **`app`** (não-superuser `NOBYPASSRLS`, `GRANT ALL`, não-`rls_bypass`); **`PALIMPSESTO_DATABASE_URL`=app; `DATABASE_URL`=migrator (alembic);** `docker-init.sql`. 
- **migrações como migrator.** **`PALIMPSESTO_REQUIRE_RLS=true`** prod. `PALIMPSESTO_ENVIRONMENT`. 
- **asyncpg pool:** não partilhar engine entre `asyncio.run`; dispose por... (tests `_dispose_shared_db_pool`). 
- **RLS:** role app não-superuser; `app.tenant_id`. troubleshooting. `make test`, `make test-integration`, `make test-cov`. 
- **docs:** `make docs`, `docs-check`. 

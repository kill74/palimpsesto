# Adicionar migração

1. `alembic revision -m "..."` (não editar 001/002; novo id a partir de 003/004). 
2. `upgrade()` + **`downgrade()` working**; idempotente-safe; `server_default`; backfill; non-superuser-safe; RLS-aware (`rls_bypass` migrator). 
3. Testar up+down+up numa BD semeada (migrator); dados intactos. 
4. Update `docs/reference/migrations.md`. **Sem mudar comportamento app numa PR só docs.**

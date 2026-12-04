# Resolução de problemas

- **RLS 0 linhas:** `app.tenant_id` vazio→**fail-closed**; `app` não-...; `SET app.tenant_id`; `app.tenant_id=''`→0. 
- **RLS inerte:** role **superuser**/`BYPASSRLS`/`rls_bypass`; `PALIMPSESTO_REQUIRE_RLS`; `FORCE`; migrator vs app. 
- **GUC `''` vs NULL**; `set_config` vs `SET LOCAL`; `SET ROLE` persistente pooled; `RESET`. 
- **asyncpg `Future attached to a different loop`/`Event loop is closed`:** pool cross-`asyncio.run`; dispose; não partilhar; `pool_pre_ping`. 
- **`test_ingest_command` isolado:** causa-raiz; conftest disposal. 
- **CLI `health` `SELECT 1`... exit≠0.** 
- **migration não commit:** `env.py` audit micro-txn. 
- **CORS `*` prod; rate limit 429; `nli_status=unavailable`; `no_evidence`.** 
Ver `docs/hardening/REPORT.md`, `FINDINGS.md`. 

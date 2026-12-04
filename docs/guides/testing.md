# Testes

- layout `tests/`; markers `integration`,`slow`; `-m not integration` vs `-m integration`. 
- **PG real vs SQLite hermético.** app role. `test_rls_integration`. 
- **RLS probe** `rls_bypass` `SET ROLE` fallback; non-superuser; pool disposal `_dispose_shared_db_pool`. 
- **`test_cli` order/`asyncio.run`; `_DB_AVAILABLE`; `test_ingest_command` causa-raiz.** 
- known flakes honest; nothing suppressed; `test_default_settings` env limpa. 

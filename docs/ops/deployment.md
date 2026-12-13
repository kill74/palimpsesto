# Deployment

- **Docker** `Dockerfile` python3.12 slim multi-stage non-root healthcheck. **compose**; **production overlay** `docker-compose.production.yml`. 
- **`make up`.** app role + migrator + `alembic upgrade head`(migrator). `PALIMPSESTO_REQUIRE_RLS=true`, `ENVIRONMENT=production`, auth!=none, CORS, rate-limit, secrets, non-superuser. `REQUIRE...`. 
- **k8s: NOT implemented.** 

## Manter a informação atualizada

- **Fontes → base:** watch-folder contínuo ou sincronização SharePoint agendada — units de exemplo (systemd) em `deploy/systemd/` (+ README com instalação/notas); em Kubernetes, um `CronJob` com a mesma CLI de sync.
- **Base → página:** a UI confirma documentos e contradições a cada 30 s enquanto está visível e mostra "Atualizado …" por painel; não é preciso recarregar a página. 

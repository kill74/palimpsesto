# Deployment

- **Docker** `Dockerfile` python3.12 slim multi-stage non-root healthcheck. **compose**; **production overlay** `docker-compose.production.yml`. 
- **`make up`.** app role + migrator + `alembic upgrade head`(migrator). `PALIMPSESTO_REQUIRE_RLS=true`, `ENVIRONMENT=production`, auth!=none, CORS, rate-limit, secrets, non-superuser. `REQUIRE...`. 
- **k8s: NOT implemented.** 

# Primeiros passos

```bash
git clone ...; cd palimpsesto
python3.12 -m venv .venv; . .venv/bin/activate
pip install -e ".[dev,docs]"
make up                      # docker-compose (db app role... ; migrator)
# migrações como migrator:
DATABASE_URL=postgresql+asyncpg://migrator:migrator_dev@localhost:5432/palimpsesto alembic upgrade head
make test
uvicorn palimpsesto.api.main:app --reload
palimpsesto health
```
Copy `.env.example`→`.env` (placeholders; **nunca comitar segredos**). Ver `local-development.md`. `PALIMPSESTO_AUTH_MODE=none` dev. 

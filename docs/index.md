# Palimpsesto

**Base de conhecimento com memória temporal para documentos versionados** (PT-PT first).

Responde não só o que os documentos dizem, mas o que diziam numa data, o que mudou entre versões e onde as fontes se contradizem. Cada resposta é ancorada em documento, versão, secção, página e validade. Quando a evidência é insuficiente, **recusa-se a adivinhar**.

> **Estado: NÃO pronto para produção.** Ver [`hardening/REPORT.md`](hardening/REPORT.md) e [`LIMITATIONS.md`](LIMITATIONS.md). A verificação completa do gate e os achados estão no relatório; itens humanos (gold sets, restauro, secrets/IdP, GDPR) pendentes.

## Por onde começar

- [Primeiros passos](guides/getting-started.md)
- [Desenvolvimento local](guides/local-development.md)
- [Arquitetura](architecture/overview.md)
- [Modelo temporal](concepts/temporal-model.md)
- [Modelo de segurança](concepts/security-model.md)
- [Referência API](reference/api.md)
- [Referência CLI](reference/cli.md)
- [Referência de configuração](reference/configuration.md)
- [Máquinas de estado](architecture/state-machines.md)
- [ADRs](adr/index.md)

## Stack

Python 3.12/3.13 · FastAPI · SQLAlchemy async + PostgreSQL 16 + pgvector (ivfflat) · Alembic · pyjwt[crypto] · httpx · asyncpg · typer/rich · Ollama (embeddings `bge-m3`, LLM `qwen2.5`, NLI `mDeBERTa-v3`) / backend NLI plugável · transformers · Pydantic-settings. Gate: `make lint`, `mypy --strict`, `make test`, `make test-integration`, `bandit -ll`, `pip-audit`, `make docs-check`.

**Fonte de verdade:** `src/palimpsesto/`, `alembic/versions/`, `tests/`, `Makefile`, `pyproject.toml`. Este site é gerado a partir deles (`make docs`) e verificado em CI.

---
*Source of truth: repositório + `docs/hardening/REPORT.md`. Última verificação: ver CI `docs`.*

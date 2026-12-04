# Visão geral da arquitetura

> PT-PT. Fonte: `src/palimpsesto/`, `alembic/versions/`, `Dockerfile`, `docker-compose*.yml`, `tests/`.

## Contexto (C4)

```mermaid
flowchart LR
    user["Cliente / CLI / API consumer"] -->|"HTTP/JSON (REST)"| api["API FastAPI<br/>Palimpsesto"]
    cli["CLI palimpsesto<br/>(typer)"] -->|async SQLAlchemy| pg
    api -->|"auth (api_key/oidc)"| auth["auth + RBAC<br/>principal -> tenant"]
    api -->|async SQLAlchemy + asyncpg| pg[("PostgreSQL 16<br/>+ pgvector<br/>RLS app.tenant_id")]
    api -->|HTTP| ollama["Ollama<br/>embeddings/LLM/NLI (opcional)"]
    api -->|HTTP| nli["NLI backend<br/>transformers/ollama/fake"]
    pg <-->|Alembic migrator| migr["migrator role"]
```

**Trust boundaries:** documentos = **dados, nunca instruções** (prompt-injection); `app` DB role não-superuser; `migrator` separado; auth fail-closed; tenant scoping 3 camadas; CORS allowlist; rate limit. Ver [`concepts/security-model.md`](../concepts/security-model.md).

## Containers

- **API** FastAPI app (`api/main.py`, `app`, lifespan): CORS→RateLimit→router `enforce_endpoint_role`+`auth_context`→`get_db`. Infra `/`,`/health`. Produção disable `/docs`.
- **CLI** `palimpsesto` (`cli/main.py`): `ingest ask search diff contradictions health`, `asyncio.run`, mesma `Database`.
- **DB** PostgreSQL 16 + pgvector; Alembic; roles `migrator`/`app`/`rls_bypass`.
- **`db`** (`db/session.py`): async engine, `Database.session`, tenant injection + RLS GUC; modelos `db/models.py`.
- **Domain**: `ingest`, `retrieval`, `temporal`, `contradictions`, `llm`, `config`.

## Componentes (serviços)

`IngestionPipeline`, `TemporalRetriever`, `TemporalAnalyzer`, `ContradictionService`, `NLIClassifier` (Protocol) + `OllamaNLIClassifier`/`TransformersNLIClassifier`/`FakeNLI`, `OllamaClient`, snapshot, chunking, parsing (PDF/DOCX/MD/TXT). Ver `docs/reference/python/`.

## Cross-cutting

- **Tenant isolation 3 camadas** (ORM `with_loader_criteria` + raw `COALESCE` + PostgreSQL RLS `tenant_isolation`; `app.tenant_id` LOCAL). 
- **Temporal**: valid time `[valid_from, valid_to)`, `as_of`, auto-close + `supersedes`, `_update_version_status`.
- **Fail-closed**: auth, RBAC, RLS, ingest, NLI `nli_status`, `no_evidence`, `nli_score` não-calibrado.

```mermaid
flowchart TB
  subgraph api["API"]
    A1[auth_context]; A2[enforce_endpoint_role]; A3[get_db]; A4[routes]; A5[schemas]
  end
  subgraph domain["Domínio"]
    I[ingest]; T[temporal]; R[retrieval]; C[contradictions]; L[llm/NLI]
  end
  subgraph db["DB"]
    S[session]; M[models]; P[(PostgreSQL pgvector RLS)]; AL[Alembic migrator]
  end
  A1-->A2-->A3-->A4-->domain; domain-->S-->P; AL-->P
```

---
*Ver [`data-model.md`](data-model.md), [`request-flows.md`](request-flows.md), [`state-machines.md`](state-machines.md), [`security-layers` in security-model](../concepts/security-model.md).*

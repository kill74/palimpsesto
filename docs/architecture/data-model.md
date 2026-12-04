# Modelo de dados

> Fonte: `src/palimpsesto/db/models.py`, `alembic/versions/001..004`. ERD verificado contra migrações + `pg_policies`. `eval_runs` global; `BigIntId`. 

## Tabelas

| tabela | PK | campos-chave | constraints / índices | tenant |
|---|---|---|---|---|
| `documents` | `id` (BigIntId) | `title`,`source_uri`,`created_at`,`updated_at`,`tenant_id` | `UNIQUE(tenant_id,title)`, `idx_*_tenant_id`, **RLS** | ✓ |
| `document_versions` | `id` | `document_id`→documents FK, `version_no`, `content_hash`, `valid_from`, `valid_to`, `ingested_at`, `supersedes_id`, `status`, `raw_path`, `tenant_id` | índices `document_id`,`valid_from/to`,`status`,`content_hash`,`supersedes`,`idx_*_tenant_id`, `UNIQUE(document_id,version_no)`? (ver 001), **RLS** | ✓ (== documento) |
| `chunks` | `id` | `version_id`→versions FK, `tenant_id`, `position`, `section`, `page`,`text`, `embedding vector(1024)`, `tsv tsvector`, `metadata` | `idx_chunks_version_id`,`idx_chunks_position`, **GIN `idx_chunks_tsv`**, **ivfflat `idx_chunks_embedding` `lists=1000`**, `idx_*_tenant_id`, **RLS** | ✓ (== versão/documento) |
| `contradictions` | `id` | `chunk_a_id`,`chunk_b_id`,`similarity`,`nli_score`,`confidence`,`status`,`model`,`tenant_id`,... | `idx_contradictions_*`, `idx_*_tenant_id`, **RLS** | ✓ |
| `eval_runs` | `id` | benchmark records | — | **global** |

## Enums

- **`version_status`** `VersionStatus`: `agendada`, `vigente`, `substituida`, `revogada`.
- **`contradiction_status`** `ContradictionStatus`: `candidata`, `pendente`, `confirmada`, `rejeitada`, `descartada`, `resolvida`.
- **`nli_status`** `NLIStatus`: `ok`, `unavailable`.
- `alignment_mode` `semantic|positional`; `change_type` (ver `temporal/classify.py`).

## Multi-tenant

`tenant_id NOT NULL server_default 'default'`; backfill filhos→pai (003); invariante tenant-filho==tenant-documento; `UNIQUE(tenant_id,title)`. `app.tenant_id` GUC + RLS `tenant_isolation` + ORM + raw. `eval_runs` global.

## ERD

```mermaid
erDiagram
    DOCUMENTS ||--o{ DOCUMENT_VERSIONS : has
    DOCUMENTS ||--o{ CHUNKS : "via versions"
    DOCUMENT_VERSIONS ||--o{ CHUNKS : has
    DOCUMENT_VERSIONS ||--o{ DOCUMENT_VERSIONS : supersedes
    CHUNKS ||--o{ CONTRADICTIONS : "chunk_a / chunk_b"
    DOCUMENTS { bigint id PK; string title; string tenant_id; datetime created_at; datetime updated_at; string source_uri }
    DOCUMENT_VERSIONS { bigint id PK; bigint document_id FK; int version_no; string content_hash; date valid_from; date valid_to; datetime ingested_at; bigint supersedes_id FK; string status; string raw_path; string tenant_id }
    CHUNKS { bigint id PK; bigint version_id FK; string tenant_id; int position; string section; int page; text text; vector embedding; tsvector tsv; json metadata }
    CONTRADICTIONS { bigint id PK; bigint chunk_a_id FK; bigint chunk_b_id FK; float similarity; float nli_score; float confidence; string status; string model; string tenant_id }
    EVAL_RUNS { bigint id PK; json data }
```

---
*Source of truth: `db/models.py`, `alembic/versions/*`, `pg_policies`, testes. RLS `tenant_isolation`.*

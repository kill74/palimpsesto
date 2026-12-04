# Fluxos de pedido (sequências)

> Fonte verificada. 

## Ingest (`POST /documents`, `POST /documents/{id}/versions`, CLI `ingest`)

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente
    participant A as API
    participant Auth as auth+RBAC
    participant P as IngestionPipeline
    participant DB as PostgreSQL+RLS
    C->>A: POST /documents
    A->>Auth: auth_context (api_key/oidc->Principal)
    Auth->>Auth: enforce_endpoint_role (editor)
    A->>P: ingest_document(...)
    P->>P: resolve path; path-traversal; ext; snapshot
    P->>DB: insert version (tenant; status agendada; hash)
    P->>P: _update_version_status; _close_previous_version
    P->>DB: insert chunks (+embedding; tsv); tenant
    P->>DB: contradictions (nli_status); commit
    P-->>A: DocumentVersion; A-->>C: 200
```
(WITH CHECK RLS; tenant; `nli_status`; IngestionError→raise.)

## `as_of` query (`GET /search`, `POST /ask`, `GET /diff`)

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente
    participant A as API
    participant R as TemporalRetriever
    participant DB as PG+RLS
    C->>A: GET /search?query&as_of
    A->>A: auth+RBAC(reader); get_db(tenant)
    A->>R: search(query, as_of, top_k, min_score, hybrid_alpha)
    R->>DB: version_id WHERE valid_from<=as_of AND (valid_to IS NULL OR valid_to>as_of) + tenant
    R->>DB: BM25 (tsv @@ sanitized tsquery) + vector (<=>) hybrid + tenant COALESCE + RLS
    R-->>A: results; A-->>C: 200
```
`POST /ask` → RAG + NLI `nli_status` + `no_evidence` + numeric grounding + `nli_score` não-calibrado.

## Diff (`GET/POST /diff`, `_diff_sections`, `align`)

```mermaid
sequenceDiagram
    autonumber
    C->>A: GET /diff version_a/version_b
    A->>DB: versions + sections + chunks (tenant; as_of)
    A->>A: extract_sections; content_sections; align_sections (1↔1 semantic||positional; _align_positional)
    A->>A: _diff_sections; _update... classify (ChangeType; nli); normalize; numbers; negations
    A->>DB: contradictions (nli_status; symmetric; tenant; 409...)
    A-->>C: DiffResult (alignment_mode; changes; summary; nli_status)
```
1↔1; **não** N↔M; `alignment_mode=semantic|positional`. 

## Auth + tenant binding (WP1)

```mermaid
sequenceDiagram
    autonumber
    C->>A: request + Authorization/X-API-Key
    A->>Auth: auth_context: api_key | validate_oidc_token (JWKS; iss/aud/exp/nbf; alg allow-list; tenant claim)
    Auth-->>A: Principal(tenant_id,roles,scopes,subject) OR 401 unauthorized
    A->>A: enforce_endpoint_role (ENDPOINT_ROLES; fail-closed 403; before validation)
    A->>DB: get_db: session(tenant=principal.tenant_id or default)
    DB->>DB: app-layer tenant filter + raw COALESCE + SET app.tenant_id LOCAL + RLS
    DB-->>A: tenant-scoped rows only (fail-closed 0; WITH CHECK; rls_bypass migrator)
```

---
*Source of truth: `api/routes`, `ingest`, `retrieval`, `temporal`, `contradictions`, `api/auth`, `api/rbac`, `db/session`.*

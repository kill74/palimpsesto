# Referência API

> Gerado a partir de `docs/openapi.json` (`make docs-openapi`); `openapi_url` disable em produção. Schema completo `docs/openapi.json`. `mkdocstrings`... 
> **Infra** `/` + `/health` (não autenticadas; fora RBAC). **Auth** + RBAC. **`PALIMPSESTO_*`.** 

## Autenticação / erros

`api_key` (`Authorization: Bearer <KEY>`/`X-API-Key`) ou `oidc`. **401 `unauthorized`** + `WWW-Authenticate`; **403** RBAC; **404**; **400**; **422**; **429+Retry-After**; `nli_status=unavailable`; `no_evidence`. Ver [`errors.md`](errors.md).

## Operações (16, não-infra)

```text
POST   /documents                                    editor   ingerir documento
GET    /documents                                    reader   listar
GET    /documents/{document_id}                      reader   
DELETE /documents/{document_id}                      admin    
POST   /documents/{document_id}/versions             editor   nova versão (path validation)
GET    /documents/{document_id}/versions             reader   
GET    /documents/{document_id}/versions/{version_id} reader   
GET    /search                                       reader   híbrido BM25+vector + as_of
POST   /ask                                          reader   RAG (nli_status/no_evidence)
GET    /diff                                         reader   
POST   /diff                                         reader   
GET    /supersedes/suggestions                       reader   
GET    /contradictions                               reader   
GET    /contradictions/{contradiction_id}            reader   
PATCH  /contradictions/{contradiction_id}            editor   transição state-machine (400/404)
DELETE /contradictions/{contradiction_id}            admin    
```
*(roles = `ENDPOINT_ROLES`.)*

## Exemplos (placeholders; `auth_mode=none` dev → sem token; prod `Bearer <TOKEN>`)

```bash
curl -X POST http://localhost:8000/documents -H 'Authorization: Bearer <TOKEN>' \
  -H 'Content-Type: application/json' -d '{"title":"Regulamento de Férias","source_uri":null}'
curl 'http://localhost:8000/search?query=ferias&as_of=2025-03-01&top_k=5' -H 'Authorization: Bearer <TOKEN>'
curl 'http://localhost:8000/diff?version_a=1&version_b=2' -H 'Authorization: Bearer <TOKEN>'
curl http://localhost:8000/health
```

## Schema completo

`docs/openapi.json`. Referência Python `docs/reference/python/`. `PATCH /contradictions/{id}` (não `POST /review`; ver FINDINGS).

---
*Source of truth: `app.openapi()`, `docs/openapi.json`, `api/rbac.ENDPOINT_ROLES`.*

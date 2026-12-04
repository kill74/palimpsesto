# Erros

> Fonte: `api/routes/*`, `api/auth.py`, `api/ratelimit.py`, `ingest/*`, `llm/nli.py`, `temporal`. 

| situação | status / sinal |
|---|---|
| sem credencial / token inválido / expirado / `alg=none` / tenant em falta | **401** `unauthorized` + `WWW-Authenticate` (segredo nunca em logs) |
| autenticado sem role | **403** |
| não registado / `scope["route"]` ausente | **403** fail-closed |
| recurso não encontrado / cross-tenant | **404** |
| body inválido / `ContradictionStatus` invalid transition / `as_of`... | **400 / 422** |
| ingestão falha / path-traversal / ficheiro inválido | `IngestionError`→HTTP 4xx/500; nunca engole (`raise`); `no_evidence`... |
| rate limit | **429 + `Retry-After`** |
| **`nli_status=unavailable`** | NLI indisponível; `nli_score=0.0`; **nunca converte em sucesso**; `no_evidence` |
| retrieval falha | `RetrievalError`→500; `/ask` nunca quebra silenciosamente... `no_evidence` |
| RLS/config | fail-fast startup (`require_rls`, auth, CORS prod); nunca loga-e-continua |
| `/health` DB down | 200 `unhealthy`; CLI `health` `SELECT 1` não engolido → exit≠0 |

`no_evidence`, `nli_status`, `nli_score` não-calibrado; `known_at` n/a. 

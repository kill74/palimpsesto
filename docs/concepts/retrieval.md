# Recuperação

> Fonte: `retrieval/temporal.py`, `contradictions/candidates.py`, testes.

## Híbrido BM25 + vector

`TemporalRetriever.search`. 
- **BM25**: `tsvector tsv` (PT) + **`tsquery` sanitização** (`to_tsquery('portuguese', ...)`, `&|!()` seguro; sem injection); `ts_rank`. 
- **Vector**: `embedding vector(1024)` + `<=>` cosine; **ivfflat `idx_chunks_embedding` `lists=1000`**; `embedding_dim`. 
- **Hybrid** `PALIMPSESTO_HYBRID_ALPHA` (0=BM25,1=vector); `retrieval_min_score`,`retrieval_top_k`. 
- **`as_of`** filtro temporal + `version_id = ANY(:ids)` bound array. **`ORDER BY score LIMIT`.** 
- Q1 BM25/Q2 KNN/Q3 híbrido medidos EXPLAIN (PG16+pgvector0.8.7): **KNN mantém `Index Scan idx_chunks_embedding`;** Q1/Q3 seq scan; RLS+fail-closed medido; `pg_authid`. ver `docs/hardening/REPORT.md`. KNN recall `probes`/`lists`/HNSW afinar; não benchmark prod. 

## Tenant + temporal

3 camadas tenant + `as_of`. `GET /search`, `POST /ask` (RAG, `nli_status`, `no_evidence`, citações, numeric grounding), `GET /diff`, `POST /diff`, `/supersedes`. 

---
*Source of truth: `retrieval/temporal.py`, `contradictions/candidates.py`, `REPORT`.*

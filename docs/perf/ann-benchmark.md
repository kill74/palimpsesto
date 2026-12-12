# ANN vs exact (real embeddings)

> Model `bge-m3`, dim 1024, 3000 chunks (50/topic x 20 topics x 3 chunks), 40 queries, seed 42, recall@10 vs exact top-10.

| strategy | recall@10 | median ms | p95 ms | build ms | index bytes |
|---|---|---|---|---|---|
| `exact` | 1.0 | 4.911 | 5.535 | None | None |
| `hnsw_ef40` | 1.0 | 0.519 | 0.774 | 445.9 | 24510464 |
| `hnsw_ef100` | 1.0 | 0.58 | 0.756 | None | None |
| `ivfflat_probes1` | 0.63 | 0.443 | 0.586 | 176.4 | 25403392 |
| `ivfflat_probes10` | 0.9975 | 0.559 | 0.687 | None | None |

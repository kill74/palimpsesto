# ANN decision: benchmarked, not shipped (yet)

Date: 2026-12-12 · Harness: `scripts/bench_ann.py` · Data: `docs/perf/ann-benchmark.md`

## Evidence (real embeddings)

- Model: production `bge-m3` (1024-d) via a local Ollama 0.40.22 server.
- Corpus: 3000 chunks (20 topics × 50 docs × 3 chunks, seeded PT-PT
  templates), 40 topic queries. PostgreSQL 16 + pgvector, scratch table.
- Exact (current behaviour): median 4.91 ms, p95 5.54 ms.
- HNSW (m=16, ef_construction=64): **recall@10 = 1.000** at both
  ef_search 40 (0.52 ms) and 100 (0.58 ms); build 446 ms; index 24.5 MB.
- IVFFlat (lists=100): probes=1 recall 0.630 (0.44 ms); probes=10
  recall 0.9975 (0.56 ms); build 176 ms; index 25.4 MB.

## Decision

**Do not ship ANN indexes in this wave. Exact search stays.**

Why, despite perfect HNSW recall here:

1. **The corpus is template-generated.** Queries paraphrase the same
   templates the chunks were sampled from, so clusters are unnaturally
   tight and recall is optimistic. Mission rule: no ANN on
   synthetic-only evidence. Real production documents (20k+ chunks,
   mixed quality, duplicates, near-ties) will not look like this.
2. **The current SQL shape cannot use an index.** Production ranking
   joins the belief CTE first, then computes distances over believed
   chunks only; the planner correctly chooses that over an index scan
   (measured in the perf audit). Using HNSW requires a
   candidate-first rewrite (ANN oversample → belief/tenant filter →
   exact fallback when short), which is a retrieval-correctness
   change: for tenants or `as_of` windows where few chunks are
   believed, oversampling can silently return fewer/worse results.
3. **Absolute gain at measured scale is small.** Exact is ~5 ms at
   3k chunks. The crossover where exact hurts (≳50k believed chunks)
   is not evidenced for current deployments.

## What would change the decision

Re-run `scripts/bench_ann.py` against a production-like corpus
(real ingested documents, ≥50k chunks) measuring **filtered** recall
(belief + tenant predicates applied, candidate-first shape with
oversample factors 2×/4×/10× and exact fallback). Ship HNSW
(m=16, ef_construction=64, ef_search=40) via migration with rollback
(drop index = exact behaviour) only if filtered recall@10 ≥ 0.99 and
exact-path latency at that scale is demonstrably user-visible.

The harness is committed and reproducible; indexes were created only
on the scratch bench table (dropped on exit). No production schema,
query shape, or retrieval contract was changed.

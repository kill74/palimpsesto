# Benchmarks (measured)

> Gerado por `make bench` (`scripts/bench.py`) em 2026-12-07 · seed 42 · 10 repetições · Python 3.15.2 · Linux-7.3.6-11-omarchy-x86_64-with-glibc2.44
> micro-benchmarks, not end-to-end latency; SLOs not claimed.

| cenário | mediana (ms) | IQR (ms) |
|---|---|---|
| `align_50x50_embedding` | 11.433 | 0.407 |
| `extract_numbers_1MB` | 47.761 | 1.415 |
| `change_kind_1MB` | 293.885 | 7.99 |
| `tsquery_long` | 0.059 | 0.001 |

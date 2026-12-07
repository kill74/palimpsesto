# Benchmarks (measured)

> Gerado por `make bench` (`scripts/bench.py`) em 2026-12-07 · seed 42 · 10 repetições · Python 3.15.2 · Linux-7.3.6-11-omarchy-x86_64-with-glibc2.44
> micro-benchmarks, not end-to-end latency; SLOs not claimed.

| cenário | mediana (ms) | IQR (ms) |
|---|---|---|
| `align_50x50_embedding` | 11.428 | 0.353 |
| `extract_numbers_1MB` | 47.743 | 1.224 |
| `change_kind_1MB` | 212.393 | 3.515 |
| `tsquery_long` | 0.06 | 0.003 |

# Benchmarks (measured)

> Gerado por `make bench` (`scripts/bench.py`) em 2026-12-12 · seed 42 · 10 repetições · Python 3.12.16 · Linux-7.3.6-17-omarchy-x86_64-with-glibc2.44
> micro-benchmarks, not end-to-end latency; SLOs not claimed.

| cenário | mediana (ms) | IQR (ms) |
|---|---|---|
| `align_50x50_embedding` | 0.611 | 0.031 |
| `extract_numbers_1MB` | 58.157 | 1.091 |
| `change_kind_1MB` | 253.589 | 4.159 |
| `tsquery_long` | 0.101 | 0.032 |

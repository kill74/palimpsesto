# Load/soak report (search, slow fake embedding provider)

Harness: `scripts/load_test.py` — real PostgreSQL + real HTTP/ASGI
stack, embedding provider faked in-process with a 300 ms delay
(burst) so pool behaviour under a slow provider is observable
without an external service. Pool explicitly sized 5+0.
`pool avg` = time-weighted simultaneously checked-out connections.

**Baseline (pre-fix, main @ fdd00c2)** — burst pins the pool:
avg 4.84 of 5 connections held during embedding waits, p50 1283 ms
(requests serialize in waves of 5).

Post-fix re-run (after the connection-release fix merges) goes in
the same table below for comparison.

| scenario | requests | errors | rps | p50 ms | p95 ms | pool max | pool avg |
|---|---|---|---|---|---|---|---|
| burst_slow_embed | 30 | 0 | 15.7 | 1283.11 | 1895.147 | 5 | 4.836 |
| sustained_15s | 226 | 0 | 15.0 | 56.126 | 57.661 | 1 | 0.4 |
| recovery_no_delay | 30 | 0 | 443.4 | 52.523 | 62.914 | 5 | 1.667 |

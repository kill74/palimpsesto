# Load/soak report (search, slow fake embedding provider)

Harness: `scripts/load_test.py` — real PostgreSQL + real HTTP/ASGI
stack, embedding provider faked in-process with a 300 ms delay
(burst) so pool behaviour under a slow provider is observable
without an external service. Pool explicitly sized 5+0.
`pool avg` = time-weighted simultaneously checked-out connections.

## Baseline (pre-fix, main @ fdd00c2)

Burst pins the pool: avg 4.84 of 5 connections held during embedding
waits, p50 1283 ms (requests serialize in waves of 5).

| scenario | requests | errors | rps | p50 ms | p95 ms | pool max | pool avg |
|---|---|---|---|---|---|---|---|
| burst_slow_embed | 30 | 0 | 15.7 | 1283.11 | 1895.147 | 5 | 4.836 |
| sustained_15s | 226 | 0 | 15.0 | 56.126 | 57.661 | 1 | 0.4 |
| recovery_no_delay | 30 | 0 | 443.4 | 52.523 | 62.914 | 5 | 1.667 |

## After the connection-release fix (main @ 7799535 + later merges)

Same harness, same seed data (re-seeded), embedding delay unchanged.

| scenario | requests | errors | rps | p50 ms | p95 ms | pool max | pool avg |
|---|---|---|---|---|---|---|---|
| burst_slow_embed | 30 | 0 | 72.5 | 365.259 | 368.615 | 5 | 0.575 |
| sustained_15s | 226 | 0 | 15.0 | 56.064 | 58.083 | 1 | 0.025 |
| recovery_no_delay | 30 | 0 | 403.4 | 37.392 | 55.564 | 5 | 1.743 |

Reading: burst pool occupancy 4.84 → 0.58 (8.4× less connection
time held during embedding waits); burst p50 1283 ms → 365 ms,
i.e. the 300 ms fake-provider delay itself with no queueing behind
a pinned pool (30 concurrent complete in one wave). Sustained
occupancy 0.40 → 0.025. No errors in any scenario; recovery after
the slow phase is immediate. Soak evidence: sustained scenario ran
226 requests over 15 s at ~15 rps with stable latency and no
connection leaks (pool depth returns to 0 between scenarios);
longer/multi-hour soak remains future work.

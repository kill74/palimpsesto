# Rate limiter: BaseHTTPMiddleware vs pure ASGI (measured)

Method: `scripts/bench_ratelimit.py` — identical one-route FastAPI app
over `httpx.ASGITransport`, in-memory stores (limits raised so nothing
is rejected), 300 requests per scenario, concurrency 1/10/50, single
event loop, Python 3.12.16, Linux x86_64. Before = `BaseHTTPMiddleware`
subclass; after = pure-ASGI callable. A no-middleware baseline app
measured ~8000 rps flat at every concurrency in the same harness.

## Before (BaseHTTPMiddleware)

| scenario | conc | rps | p50 (ms) | p95 (ms) | p99 (ms) |
|---|---|---|---|---|---|
| disabled | 1 | 3837 | 0.22 | 0.28 | 0.39 |
| disabled | 10 | 4933 | 1.38 | 1.71 | 2.12 |
| disabled | 50 | 3725 | 6.11 | 31.12 | 32.06 |
| enabled-authenticated | 1 | 4384 | 0.21 | 0.29 | 0.40 |
| enabled-authenticated | 10 | 4933 | 1.38 | 1.71 | 2.02 |
| enabled-authenticated | 50 | 3722 | 5.99 | 33.10 | 34.08 |
| enabled-unauthenticated | 1 | 4493 | 0.21 | 0.23 | 0.31 |
| enabled-unauthenticated | 10 | 4890 | 1.38 | 1.82 | 2.09 |
| enabled-unauthenticated | 50 | 3748 | 5.87 | 34.04 | 34.97 |

## After (pure ASGI)

| scenario | conc | rps | p50 (ms) | p95 (ms) | p99 (ms) |
|---|---|---|---|---|---|
| disabled | 1 | 7448 | 0.12 | 0.19 | 0.33 |
| disabled | 10 | 7161 | 0.12 | 0.20 | 0.27 |
| disabled | 50 | 7804 | 0.12 | 0.14 | 0.20 |
| enabled-authenticated | 1 | 7828 | 0.12 | 0.14 | 0.21 |
| enabled-authenticated | 10 | 7677 | 0.12 | 0.17 | 0.24 |
| enabled-authenticated | 50 | 7795 | 0.12 | 0.14 | 0.21 |
| enabled-unauthenticated | 1 | 7776 | 0.12 | 0.16 | 0.24 |
| enabled-unauthenticated | 10 | 7927 | 0.12 | 0.15 | 0.23 |
| enabled-unauthenticated | 50 | 7971 | 0.12 | 0.15 | 0.22 |

## Reading

- Throughput ~3700–4900 → ~7200–8000 rps (≈ no-middleware baseline):
  the Starlette wrapper's per-request object/task-group overhead, not
  the store check, was the cost (disabled and enabled were previously
  indistinguishable).
- Tail latency at concurrency 50 collapses (p99 ~32–35 ms → ~0.2 ms):
  the wrapper serializes concurrent requests through its task group.
- With Redis the store RTT dominates either way; the ASGI rewrite
  removes the fixed per-request tax in both backends and when
  limiting is disabled (default).

Semantics preserved and covered by tests: two tiers, auth-peek
pre-check (skipped for unauthenticated, same verdict from `check`),
401 recording against the auth budget, fail-open on store errors,
exempt paths, non-HTTP scope pass-through, downstream exception
propagation. Client identity comes from the ASGI scope peer (no
forwarded-header trust was added or removed).

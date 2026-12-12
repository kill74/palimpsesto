"""Benchmark RateLimitMiddleware overhead (current implementation).

Scenarios: disabled / enabled-authenticated / enabled-unauthenticated
at concurrency 1/10/50. Prints rps + p50/p95/p99 latency per scenario.
Run: `python scripts/bench_ratelimit.py` (results table:
`docs/perf/ratelimit-asgi-benchmark.md`).
"""

from __future__ import annotations

import asyncio
import time

import httpx
from fastapi import FastAPI

from palimpsesto.api.ratelimit import RateLimitMiddleware
from palimpsesto.config import settings


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware)

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        return {"ok": "1"}

    return app


async def _run_one(client: httpx.AsyncClient, headers: dict[str, str]) -> float:
    start = time.perf_counter()
    resp = await client.get("/ping", headers=headers)
    assert resp.status_code == 200
    return (time.perf_counter() - start) * 1000.0


async def _scenario(name: str, headers: dict[str, str], concurrency: int, total: int) -> None:
    app = _app()
    transport = httpx.ASGITransport(app=app)
    latencies: list[float] = []
    started = time.perf_counter()
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        sem = asyncio.Semaphore(concurrency)

        async def _bounded() -> None:
            async with sem:
                latencies.append(await _run_one(client, headers))

        await asyncio.gather(*[_bounded() for _ in range(total)])
    elapsed = time.perf_counter() - started
    latencies.sort()

    def pct(p: float) -> float:
        return latencies[min(len(latencies) - 1, int(p * len(latencies)))]

    print(
        f"{name:28s} conc={concurrency:3d} n={total} "
        f"rps={total / elapsed:9.0f} p50={pct(0.50):7.2f}ms "
        f"p95={pct(0.95):7.2f}ms p99={pct(0.99):7.2f}ms"
    )


async def main() -> None:
    """Run all scenarios (disabled/enabled × auth × concurrency)."""
    settings.rate_limit_requests = 100000
    settings.rate_limit_auth_requests = 100000
    scenarios = []
    for enabled, label in ((False, "disabled"), (True, "enabled")):
        settings.rate_limit_enabled = enabled
        if enabled:
            scenarios.append((f"{label}-authenticated", {"Authorization": "Bearer x"}))
            scenarios.append((f"{label}-unauthenticated", {}))
        else:
            scenarios.append((label, {"Authorization": "Bearer x"}))
    for name, headers in scenarios:
        for conc in (1, 10, 50):
            await _scenario(name, headers, conc, 300)


if __name__ == "__main__":
    asyncio.run(main())

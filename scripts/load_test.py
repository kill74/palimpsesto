"""Bounded load/soak harness for search under a slow embedding provider.

Scenarios (all against a disposable PostgreSQL via --database-url):
1. burst: 30 concurrent /search with a 300 ms fake embedding delay.
2. sustained: ~15 rps of mixed /search + /health for 15 s (delay 50 ms).
3. recovery: 30 concurrent /search with the delay removed.

The embedding provider is faked in-process (`OllamaClient.embed`
sleeps), so no external service is needed; the DB, pool and HTTP
stack are real. Pool occupancy is measured with SQLAlchemy
checkout/checkin events: the metric that distinguishes the
connection-release fix is the time-weighted average number of
simultaneously checked-out connections during the burst (pinned
~pool-size while embeds wait vs brief spikes when released).

Safety: explicit concurrency/duration caps, error-rate abort,
scratch tenant only, refuses non-localhost DBs without
`--allow-remote`. Seeded rows are left in the `loadtest` tenant for
inspection; the operator owns the disposable database.

Run: `python scripts/load_test.py --database-url URL [--out PATH]`
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import date
from typing import Any

import httpx
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

SEED = 42


class PoolTracker:
    """Checkout/checkin counter with time-weighted occupancy."""

    def __init__(self) -> None:
        """Start empty; transitions recorded as (timestamp, depth)."""
        self.depth = 0
        self.max_depth = 0
        self.transitions: list[tuple[float, int]] = []

    def checkout(self, *_a: Any) -> None:
        """Record one pool checkout."""
        self.depth += 1
        self.max_depth = max(self.max_depth, self.depth)
        self.transitions.append((time.perf_counter(), self.depth))

    def checkin(self, *_a: Any) -> None:
        """Record one pool checkin."""
        self.depth = max(0, self.depth - 1)
        self.transitions.append((time.perf_counter(), self.depth))

    def reset(self) -> None:
        """Clear counters between scenarios."""
        self.depth = 0
        self.max_depth = 0
        self.transitions = []

    def time_weighted_avg(self, start: float, end: float) -> float:
        """Average concurrent checkouts over [start, end] (0 if empty)."""
        if end <= start or not self.transitions:
            return 0.0
        points = [(start, 0)] + [(t, d) for t, d in self.transitions if start <= t <= end]
        points.append((end, points[-1][1]))
        area = sum(
            depth * (t2 - t1) for (t1, depth), (t2, _d2) in zip(points, points[1:], strict=False)
        )
        return area / (end - start)


def _pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(p * len(ordered)))] * 1000.0, 3)


async def seed(engine: Any) -> None:
    """Insert one loadtest document with 200 embedded chunks (2 versions)."""
    import numpy as np

    rng = np.random.default_rng(SEED)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM documents WHERE tenant_id = 'loadtest'"))
        doc_id = (
            await conn.execute(
                text(
                    "INSERT INTO documents(title, tenant_id) VALUES ('Load Doc','loadtest') RETURNING id"
                )
            )
        ).scalar_one()
        for version_no in (1, 2):
            vid = (
                await conn.execute(
                    text(
                        "INSERT INTO document_versions(document_id, tenant_id, version_no, "
                        "content_hash, valid_from, valid_to, status, known_from, known_to) VALUES "
                        "(:d,'loadtest',:v,:h,:vf,:vt,'vigente', now() - interval '2 days', "
                        "CASE WHEN :v=1 THEN now() - interval '1 day' END) RETURNING id"
                    ),
                    {
                        "d": doc_id,
                        "v": version_no,
                        "h": f"load-{version_no}-{SEED}",
                        "vf": date(2024, 1, 1) if version_no == 1 else date(2025, 1, 1),
                        "vt": date(2025, 1, 1) if version_no == 1 else None,
                    },
                )
            ).scalar_one()
            for pos in range(100):
                emb = rng.random(1024).tolist()
                await conn.execute(
                    text(
                        "INSERT INTO chunks(version_id, tenant_id, section, position, text, embedding) "
                        "VALUES (:v,'loadtest','S',:p,:t, CAST(:e AS vector))"
                    ),
                    {
                        "v": vid,
                        "p": pos,
                        "t": f"ferias subsidio clausula {pos} dias uteis documento de carga",
                        "e": str(emb),
                    },
                )


async def main() -> int:
    """Run burst/sustained/recovery scenarios; print JSON + optional report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument(
        "--seed-url",
        default="",
        help="URL for seeding (migrator/bypass role; defaults to --database-url)",
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--out", default="")
    parser.add_argument("--allow-remote", action="store_true")
    args = parser.parse_args()
    if (
        not args.allow_remote
        and "localhost" not in args.database_url
        and "127.0.0.1" not in args.database_url
    ):
        raise SystemExit("refusing non-localhost database without --allow-remote")

    from palimpsesto.api import main as api_main
    from palimpsesto.db.session import Database, get_db
    from palimpsesto.llm.client import OllamaClient

    # Small explicit pool so pinning is observable at low concurrency.
    database = Database(args.database_url)
    engine = create_async_engine(args.database_url, pool_size=5, max_overflow=0, pool_pre_ping=True)
    database.engine = engine
    database.session_factory = async_sessionmaker(
        bind=engine, expire_on_commit=False, autoflush=False
    )
    tracker = PoolTracker()
    event.listen(engine.sync_engine.pool, "checkout", tracker.checkout)
    event.listen(engine.sync_engine.pool, "checkin", tracker.checkin)

    if args.seed_url:
        seed_engine = create_async_engine(args.seed_url)
        try:
            await seed(seed_engine)
        finally:
            await seed_engine.dispose()
    else:
        await seed(engine)

    delay = {"seconds": 0.0}

    async def _slow_embed(self: Any, _text: str, _model: str | None = None) -> list[float]:
        del self, _model  # fake provider: instance/model irrelevant
        if delay["seconds"]:
            await asyncio.sleep(delay["seconds"])
        return [0.1] * 1024

    OllamaClient.embed = _slow_embed  # type: ignore[method-assign]

    async def _get_db_override() -> Any:
        async with database.session(tenant_id="loadtest") as session:
            yield session

    api_main.app.dependency_overrides[get_db] = _get_db_override
    transport = httpx.ASGITransport(app=api_main.app)

    async def _timed(client: httpx.AsyncClient, path: str) -> float:
        start = time.perf_counter()
        resp = await client.get(path)
        if resp.status_code != 200:
            raise RuntimeError(f"{path} -> {resp.status_code}")
        return time.perf_counter() - start

    async def _burst(client: httpx.AsyncClient, n: int) -> dict[str, Any]:
        tracker.reset()
        start = time.perf_counter()
        results = await asyncio.gather(
            *(_timed(client, "/search?q=ferias&hybrid_alpha=0.5") for _ in range(n)),
            return_exceptions=True,
        )
        elapsed = time.perf_counter() - start
        errors = [r for r in results if isinstance(r, Exception)]
        latencies = [float(r) for r in results if not isinstance(r, Exception)]
        return {
            "requests": n,
            "errors": len(errors),
            "elapsed_s": round(elapsed, 3),
            "rps": round(n / elapsed, 1) if elapsed else 0,
            "latency_p50_ms": _pct(latencies, 0.50) if latencies else None,
            "latency_p95_ms": _pct(latencies, 0.95) if latencies else None,
            "pool_max_concurrent": tracker.max_depth,
            "pool_time_weighted_avg": round(
                tracker.time_weighted_avg(start, time.perf_counter()), 3
            ),
        }

    report: dict[str, Any] = {"pool_size": 5, "scenarios": {}}
    async with httpx.AsyncClient(transport=transport, base_url="http://t", timeout=60.0) as client:
        delay["seconds"] = 0.3
        report["scenarios"]["burst_slow_embed"] = await _burst(client, 30)
        if report["scenarios"]["burst_slow_embed"]["errors"] > 3:
            print("aborting: burst error rate too high", file=sys.stderr)
            print(json.dumps(report, indent=2))
            return 1

        delay["seconds"] = 0.05
        tracker.reset()
        sustained_start = time.perf_counter()
        latencies: list[float] = []
        errors = 0
        deadline = sustained_start + 15.0
        sem = asyncio.Semaphore(10)

        async def _sustained_one(path: str) -> None:
            nonlocal errors
            async with sem:
                try:
                    latencies.append(await _timed(client, path))
                except Exception:  # noqa: BLE001 - counted below
                    errors += 1

        tasks = []
        tick = sustained_start
        while tick < deadline:
            tasks.append(asyncio.create_task(_sustained_one("/search?q=ferias&hybrid_alpha=0.5")))
            tasks.append(asyncio.create_task(_sustained_one("/health")))
            tick += 2 / 15.0  # two requests per tick ≈ 15 rps
            await asyncio.sleep(max(0.0, tick - time.perf_counter()))
        await asyncio.gather(*tasks)
        sustained_end = time.perf_counter()
        total = len(tasks)
        report["scenarios"]["sustained_15s"] = {
            "requests": total,
            "errors": errors,
            "elapsed_s": round(sustained_end - sustained_start, 3),
            "rps": round(total / (sustained_end - sustained_start), 1),
            "latency_p50_ms": _pct(latencies, 0.50) if latencies else None,
            "latency_p95_ms": _pct(latencies, 0.95) if latencies else None,
            "pool_max_concurrent": tracker.max_depth,
            "pool_time_weighted_avg": round(
                tracker.time_weighted_avg(sustained_start, sustained_end), 3
            ),
        }

        delay["seconds"] = 0.0
        report["scenarios"]["recovery_no_delay"] = await _burst(client, 30)

    await engine.dispose()
    print(json.dumps(report, indent=2))
    if args.out:
        lines = [
            "# Load/soak report (search, slow fake embedding provider)",
            "",
            "Pool size 5 (explicit), burst=30 concurrent, sustained ~15 rps/15s.",
            "",
            "| scenario | requests | errors | rps | p50 ms | p95 ms | pool max | pool avg |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for name, row in report["scenarios"].items():
            lines.append(
                f"| {name} | {row['requests']} | {row['errors']} | {row['rps']} | "
                f"{row['latency_p50_ms']} | {row['latency_p95_ms']} | "
                f"{row['pool_max_concurrent']} | {row['pool_time_weighted_avg']} |"
            )
        from pathlib import Path

        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"wrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

"""Minimal Prometheus-text metrics (no external dependency).

Thread-safe counters and latency summaries exposed in the Prometheus text
exposition format. Intentionally small: enough for request counts, status
codes and latency sum/count. Recording is always on; the `/metrics` endpoint
is gated by `PALIMPSESTO_METRICS_ENABLED` (default off) because metrics can
reveal traffic patterns.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Any

_LOCK = threading.Lock()
_COUNTERS: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
_SUMMARIES: dict[tuple[str, tuple[tuple[str, str], ...]], list[float]] = defaultdict(
    lambda: [0.0, 0.0]
)
_TYPES: dict[str, str] = {}
_HELP: dict[str, str] = {}


def _labels(labels: dict[str, str] | None) -> tuple[tuple[str, str], ...]:
    """Sorted, hashable label tuple (stable exposition order)."""
    return tuple(sorted((labels or {}).items()))


def inc(name: str, labels: dict[str, str] | None = None, value: float = 1.0) -> None:
    """Increment a counter."""
    with _LOCK:
        _TYPES.setdefault(name, "counter")
        _COUNTERS[(name, _labels(labels))] += value


def observe(name: str, value: float, labels: dict[str, str] | None = None) -> None:
    """Record one observation in a summary (sum, count)."""
    with _LOCK:
        _TYPES.setdefault(name, "summary")
        bucket = _SUMMARIES[(name, _labels(labels))]
        bucket[0] += value
        bucket[1] += 1.0


def reset() -> None:
    """Clear all metrics (tests, or process restart)."""
    with _LOCK:
        _COUNTERS.clear()
        _SUMMARIES.clear()
        _TYPES.clear()
        _HELP.clear()


def _fmt_labels(labels: tuple[tuple[str, str], ...]) -> str:
    """Render labels as `{k="v",...}` (empty string when there are none)."""
    return ("{" + ",".join(f'{k}="{v}"' for k, v in labels) + "}") if labels else ""


def render() -> str:
    """Render all metrics in Prometheus text exposition format."""
    lines: list[str] = []
    with _LOCK:
        for name in sorted(_TYPES):
            lines.append(f"# TYPE {name} {_TYPES[name]}")
            if _TYPES[name] == "counter":
                for (metric, labels), value in sorted(_COUNTERS.items()):
                    if metric == name:
                        lines.append(f"{name}{_fmt_labels(labels)} {float(value)}")
            else:
                for (metric, labels), (total, count) in sorted(_SUMMARIES.items()):
                    if metric != name:
                        continue
                    base = _fmt_labels(labels)
                    lines.append(f"{name}_sum{base} {round(total, 6)}")
                    lines.append(f"{name}_count{base} {int(count)}")
    return "\n".join(lines) + ("\n" if lines else "")


class MetricsMiddleware:
    """Record request counts and latency by method/template/status."""

    def __init__(self, app: Any) -> None:
        """Wrap an ASGI app."""
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """ASGI entry point (no BaseHTTPMiddleware overhead)."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        status = {"code": 500}

        async def _send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status["code"] = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            elapsed = time.perf_counter() - start
            route = scope.get("route")
            path = getattr(route, "path", None) or scope.get("path", "unknown")
            labels = {
                "method": scope.get("method", "?"),
                "path": path,
                "status": str(status["code"]),
            }
            inc("palimpsesto_http_requests_total", labels)
            observe(
                "palimpsesto_http_request_duration_seconds",
                elapsed,
                {"method": labels["method"], "path": path},
            )

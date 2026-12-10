"""Minimal Prometheus-text metrics (no external dependency).

In-process, thread-safe counters and latency summaries rendered in the
Prometheus text exposition format. Recording is always on (the cost is
one dict update per request); only the ``/metrics`` exposition endpoint
is gated, by ``PALIMPSESTO_METRICS_ENABLED`` (default off), because
traffic data is operationally sensitive.

CARDINALITY INVARIANT (load-bearing): series are keyed by
``(metric name, sorted label tuple)`` and live forever until ``reset``.
Every label value must therefore come from a small bounded set. The
middleware enforces this by labeling HTTP series with the matched route
*template* (``/documents/{document_id}``) and the fixed string
``"unmatched"`` for paths no route matched -- never the concrete URL,
tenant, user, or query parameters, any of which would let an attacker
grow memory and Prometheus cardinality without bound by inventing
unique paths. Anyone adding a label value here must be able to bound
its distinct count a priori.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Any

_KNOWN_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})

_LOCK = threading.Lock()
_COUNTERS: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
_SUMMARIES: dict[tuple[str, tuple[tuple[str, str], ...]], list[float]] = defaultdict(
    lambda: [0.0, 0.0]
)
_TYPES: dict[str, str] = {}
_HELP: dict[str, str] = {}


def _labels(labels: dict[str, str] | None) -> tuple[tuple[str, str], ...]:
    """Canonicalize a label mapping into a hashable, stably ordered key.

    Args:
        labels: Label mapping, or None for a label-less series.

    Returns:
        Items sorted by label name, so ``{"a": "1", "b": "2"}`` and its
        reverse insertion order map to the same series. Sorting also
        makes exposition order deterministic across scrapes.
    """
    return tuple(sorted((labels or {}).items()))


def inc(name: str, labels: dict[str, str] | None = None, value: float = 1.0) -> None:
    """Increment counter ``name`` by ``value`` under ``labels``.

    Args:
        name: Metric name. The first write fixes the metric's type as
            ``counter`` for the process lifetime (or until ``reset``);
            using one name as both counter and summary is unsupported.
        labels: Label mapping; values must be bounded-cardinality (see
            the module docstring). None means a single unlabeled series.
        value: Amount to add; counters here only ever grow by positive
            amounts in practice, but no sign is enforced.

    Notes:
        Thread-safe: the global lock serializes the type registration
        and the increment, so concurrent ASGI workers in threads cannot
        lose updates.
    """
    with _LOCK:
        _TYPES.setdefault(name, "counter")
        _COUNTERS[(name, _labels(labels))] += value


def observe(name: str, value: float, labels: dict[str, str] | None = None) -> None:
    """Record one observation in summary ``name`` (rendered as sum+count).

    Args:
        name: Metric name; first write fixes its type as ``summary``.
        value: Observed quantity (seconds for latencies).
        labels: Label mapping with bounded-cardinality values, as on
            ``inc``.

    Notes:
        No quantile buckets are kept -- by design. Summaries expose only
        aggregate sum and count, from which Prometheus derives rates and
        averages; per-request values are not retained.
    """
    with _LOCK:
        _TYPES.setdefault(name, "summary")
        bucket = _SUMMARIES[(name, _labels(labels))]
        bucket[0] += value
        bucket[1] += 1.0


def reset() -> None:
    """Clear all counters, summaries, and registered types (tests)."""
    with _LOCK:
        _COUNTERS.clear()
        _SUMMARIES.clear()
        _TYPES.clear()
        _HELP.clear()


def _fmt_labels(labels: tuple[tuple[str, str], ...]) -> str:
    """Render a canonical label tuple in Prometheus ``{k="v",...}`` form.

    Args:
        labels: Sorted label items from ``_labels``.

    Returns:
        The braced label set, or an empty string for label-less series
        (exposition omits braces entirely in that case). Values are
        interpolated verbatim; callers must not pass values containing
        quotes or newlines (the middleware's values never do).
    """
    return ("{" + ",".join(f'{k}="{v}"' for k, v in labels) + "}") if labels else ""


def render() -> str:
    """Render every registered metric in Prometheus text exposition format.

    Returns:
        ``# TYPE`` lines plus series values, counters as
        ``name{labels} value`` and summaries expanded to
        ``name_sum``/``name_count`` pairs, with a trailing newline.
        Empty string when nothing has been recorded yet. Metric names
        are sorted for stable scrapes; ``# HELP`` lines are not emitted.
        The snapshot is taken under the global lock, so a scrape never
        observes a half-updated counter.
    """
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
    """Record HTTP request counts and durations as an ASGI middleware.

    Implemented as raw ASGI (not ``BaseHTTPMiddleware``) to avoid that
    helper's buffering overhead and its known interactions with
    streaming responses. Recording happens in a ``finally`` block, so
    requests that raise mid-flight are still counted -- with status
    500 when no response status was ever sent.
    """

    def __init__(self, app: Any) -> None:
        """Wrap an ASGI application.

        Args:
            app: Downstream ASGI callable.
        """
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """Pass the scope downstream, then record count and latency.

        Args:
            scope: ASGI connection scope. Non-HTTP scopes (websocket,
                lifespan) pass through unrecorded.
            receive: ASGI receive callable, forwarded untouched.
            send: ASGI send callable; wrapped only to observe the
                response-start status code.

        Notes:
            The ``path`` label is the matched route template from the
            scope, or the fixed ``"unmatched"`` when routing produced
            none -- this is the cardinality guard described in the
            module docstring. Recording is unconditional (endpoint
            gating lives in ``main.metrics_endpoint``), including for
            ``/metrics`` and probe routes themselves.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        status = {"code": 500}

        async def _send(message: dict[str, Any]) -> None:
            """Capture the response status, then forward the message unchanged.

            Args:
                message: ASGI message; only ``http.response.start``
                    (which carries the status) is inspected.
            """
            if message["type"] == "http.response.start":
                status["code"] = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            elapsed = time.perf_counter() - start
            route = scope.get("route")
            # Template-or-"unmatched" only: concrete paths would leak
            # unbounded cardinality into labels (see module docstring).
            path = getattr(route, "path", None) or "unmatched"
            # Method allowlist: the wire token is client-controlled, and
            # invented methods must not grow label cardinality either.
            _method = scope.get("method", "?")
            method = _method if _method in _KNOWN_METHODS else "OTHER"
            labels = {
                "method": method,
                "path": path,
                "status": str(status["code"]),
            }
            inc("palimpsesto_http_requests_total", labels)
            observe(
                "palimpsesto_http_request_duration_seconds",
                elapsed,
                {"method": labels["method"], "path": path},
            )

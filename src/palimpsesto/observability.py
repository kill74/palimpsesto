"""OpenTelemetry tracing (API-only instrumentation; SDK optional).

The `opentelemetry-api` dependency is always present, so `span()` is safe and a
no-op until a provider is configured. `configure_tracing()` installs an OTLP
exporting provider only when `PALIMPSESTO_OTEL_ENABLED=true` and the SDK extra
(`pip install -e ".[otel]"`) is installed.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace

_TRACER_NAME = "palimpsesto"
_ATTR_TYPES = (str, bool, int, float)


def get_tracer() -> trace.Tracer:
    """Return the Palimpsesto tracer (no-op provider by default)."""
    return trace.get_tracer(_TRACER_NAME)


def configure_tracing(force: bool = False) -> bool:
    """Install an OTLP tracer provider when enabled and the SDK is available.

    Args:
        force: Bypass the `PALIMPSESTO_OTEL_ENABLED` flag (tests only).

    Returns:
        True if a provider was configured, False otherwise (never raises for a
        missing optional dependency).
    """
    from palimpsesto.config import settings

    if not (force or settings.otel_enabled):
        return False
    try:
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        return False
    provider = TracerProvider(
        resource=Resource.create({"service.name": settings.otel_service_name})
    )
    endpoint = settings.otel_exporter_endpoint
    if endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        except ImportError:
            return False
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    return True


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[trace.Span]:
    """Start a span as the current span; attributes are coerced to OTel types.

    Args:
        name: Span name.
        **attributes: Attribute key/values (non-scalars are stringified).

    Yields:
        trace.Span: The current span (no-op when no provider is configured).
    """
    with get_tracer().start_as_current_span(name) as current:
        for key, value in attributes.items():
            current.set_attribute(key, value if isinstance(value, _ATTR_TYPES) else str(value))
        yield current


class TracingMiddleware:
    """ASGI middleware creating one server span per HTTP request."""

    def __init__(self, app: Any) -> None:
        """Wrap an ASGI application."""
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """Wrap the request/response cycle in a span."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = {"code": 500}

        async def _send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status["code"] = int(message["status"])
            await send(message)

        with span(
            "HTTP " + str(scope.get("method", "?")),
            **{
                "http.method": scope.get("method", "?"),
                "http.route": scope.get("path", "?"),
            },
        ) as current:
            await self.app(scope, receive, _send)
            current.set_attribute("http.status_code", status["code"])

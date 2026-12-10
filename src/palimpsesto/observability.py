"""OpenTelemetry tracing (API-only instrumentation; SDK optional).

Optional-provider behaviour is the design point: the
``opentelemetry-api`` dependency is always present, so instrumented
code (``span()``, ``TracingMiddleware``) is safe to run in every
deployment, and is a no-op until a real provider is installed.
``configure_tracing()`` installs an OTLP-exporting provider only when
``PALIMPSESTO_OTEL_ENABLED=true`` (or ``force=True``) **and** the SDK
extra (``pip install -e ".[otel]"``) is present. Every missing-piece
path returns ``False`` instead of raising: a host without the OTEL
extra must never fail to start because tracing is unavailable.

Caveats callers should know: with an endpoint configured but the OTLP
exporter missing, nothing is installed at all; with no endpoint, an
installed provider has no span processor and therefore exports
nothing (spans exist only in-process). OTEL's global
``set_tracer_provider`` honours the first provider set in a process,
so a second ``configure_tracing()`` call may not take effect even
when it returns ``True``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace

_TRACER_NAME = "palimpsesto"
_ATTR_TYPES = (str, bool, int, float)


def get_tracer() -> trace.Tracer:
    """Return the Palimpsesto tracer (a no-op tracer until a provider is set)."""
    return trace.get_tracer(_TRACER_NAME)


def configure_tracing(force: bool = False) -> bool:
    """Install an OTLP tracer provider when enabled and the SDK is available.

    Never raises for a missing optional dependency: disabled config,
    a missing SDK extra, or a missing OTLP exporter (when an endpoint
    is configured) all return ``False`` and leave the no-op API tracer
    in place. When ``otel_exporter_endpoint`` is unset, the installed
    provider has no processor and exports nothing — wiring it up
    later requires setting the endpoint and restarting. Intended to
    be called once at startup; OTEL keeps the first global provider,
    so repeat calls may silently not replace it.

    Args:
        force: Bypass the ``PALIMPSESTO_OTEL_ENABLED`` flag (tests only).

    Returns:
        True if the SDK path was taken and a provider was installed
        via ``trace.set_tracer_provider``; False otherwise.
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
    """Start a span as the current span; coerce attributes to OTel types.

    Scalar values (``str``/``bool``/``int``/``float``) are set as-is.
    Anything else — including sequences, which OTEL technically
    supports as homogeneous attribute arrays — is stringified whole
    via ``str(value)``, so callers passing lists/objects get a readable
    attribute instead of an OTEL type error. With no provider
    configured the span is a no-op and this costs one attribute loop.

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
    """ASGI middleware creating one server span per HTTP request.

    Non-HTTP scopes (lifespan, websocket) pass through unwrapped.
    The response status is captured by intercepting the first
    ``http.response.start`` message; ``http.status_code`` is set only
    after the inner app returns normally — if the app raises, the
    exception propagates (OTEL records it on the span) and the status
    attribute is left unset rather than guessed. ``http.route`` uses
    the raw request path, so spans are per-path, not per-template.
    """

    def __init__(self, app: Any) -> None:
        """Wrap an ASGI application.

        Args:
            app: The downstream ASGI application callable.
        """
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """Wrap the request/response cycle in a span.

        Args:
            scope: ASGI connection scope; must carry ``"type"``.
            receive: ASGI receive callable, forwarded untouched.
            send: ASGI send callable, wrapped to observe the status.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = {"code": 500}

        async def _send(message: dict[str, Any]) -> None:
            """Record the response status, then forward the message unchanged."""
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
            # Replace the raw path with the matched route template when
            # routing has populated it (raw paths explode span cardinality
            # in tracing backends exactly like metric labels would).
            _route = scope.get("route")
            _template = getattr(_route, "path", None)
            if _template:
                current.set_attribute("http.route", _template)

"""FastAPI application assembly for Palimpsesto.

Responsibilities kept here, deliberately separate from the route modules:

- Lifespan/startup: configure logging and tracing, prove the database is
  reachable, optionally (``PALIMPSESTO_REQUIRE_RLS=true``) prove row-level
  security actually binds this role, and fail fast on insecure production
  configuration. Any startup failure aborts boot; the engine is disposed in
  a ``finally`` block so startup failures and shutdown cancellation cannot
  leak the connection pool.
- Middleware: tracing, metrics recording, rate limiting, and CORS.
  Recording/exposition and rate limiting are config-gated (default off), so
  importing this module is safe in tests and development.
- Routing: the versioned resource/cacheable API lives on ``api_router`` and
  is mounted behind ``enforce_endpoint_role`` -- an authentication (via
  ``auth_context``) then per-endpoint minimum-role check that is
  fail-closed for unregistered endpoints (see ``palimpsesto.api.rbac``).
  Authentication runs before route dependencies such as ``get_db``, so the
  tenant-scoped session layer can read ``request.state.principal``.
- Unauthenticated infrastructure endpoints defined directly on the app:
  ``/``, ``/health``, ``/ready`` and ``/metrics``. They are intentionally
  outside ``api_router`` (load-balancer probes and Prometheus scraping
  carry no tenant credentials); ``/metrics`` additionally stays 404 unless
  ``PALIMPSESTO_METRICS_ENABLED=true``, requires
  ``PALIMPSESTO_METRICS_API_KEY`` (``Bearer``/``X-API-Key``) when one is
  configured, and must only be enabled on a trusted/internal network.

Interactive docs and the OpenAPI schema are disabled when the settings
snapshot taken at import time reports ``environment="production"``.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from palimpsesto import __version__
from palimpsesto.api.metrics import MetricsMiddleware, render
from palimpsesto.api.ratelimit import RateLimitMiddleware
from palimpsesto.api.rbac import enforce_endpoint_role
from palimpsesto.api.routes import api_router
from palimpsesto.api.routes.ui import router as ui_router
from palimpsesto.config import settings
from palimpsesto.db.session import db, verify_rls_binding
from palimpsesto.observability import TracingMiddleware, configure_tracing

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Run startup checks, serve, then always dispose the engine pool.

    Args:
        _app: FastAPI application instance supplied by the lifespan
            protocol; unused because all state lives in module-level
            singletons (``db``, ``settings``).

    Yields:
        None: Once, after logging/tracing are configured, the database
            answers ``SELECT 1``, mandatory RLS binding has been verified,
            and the production configuration has passed validation.

    Raises:
        Exception: Whatever the database probe or
            ``fail_fast_if_insecure_production`` raises. Startup is
            all-or-nothing: there is no degraded "serve without a
            database" mode, because every tenant-scoped route needs it.

    Notes:
        Disposal (``db.close()``) runs in ``finally`` and therefore also
        covers the startup-failure path and cancellation during
        shutdown; previously the engine leaked whenever a startup check
        raised.
    """
    from palimpsesto.log_config import configure_logging

    configure_logging()
    configure_tracing()
    logger.info("Starting Palimpsesto API")
    try:
        try:
            async with db.session() as session:
                await session.execute(text("SELECT 1"))
                if settings.require_rls:
                    # Fail fast if RLS would be inert (superuser role) or the
                    # policies were never applied — never log and continue.
                    await verify_rls_binding(session)
            logger.info("Database connection established")
            from palimpsesto.api.auth import fail_fast_if_insecure_production

            fail_fast_if_insecure_production()
        except Exception:
            logger.exception("Failed to connect to database")
            raise
        yield
    finally:
        # Disposal covers startup failure too (previously the engine leaked
        # whenever the startup checks above raised), and runs even if the
        # app is cancelled during shutdown.
        logger.info("Shutting down Palimpsesto API")
        await db.close()


# Read once at import: toggling docs at runtime is not a supported mode.
_is_production = settings.environment.lower() in {"production", "staging"}

if _is_production:
    # Fail fast at construction too, not only in the lifespan: serving
    # with `--lifespan off` or mounting the app embedded must not skip
    # the production hardening checks entirely.
    from palimpsesto.api.auth import fail_fast_if_insecure_production

    fail_fast_if_insecure_production()

app = FastAPI(
    title="Palimpsesto",
    description="Base de conhecimento com memória temporal para documentos versionados",
    version=__version__,
    lifespan=lifespan,
    # Disable interactive docs/openapi in production
    docs_url=None if _is_production else "/docs",
    redoc_url=None if _is_production else "/redoc",
    openapi_url=None if _is_production else "/openapi.json",
)

# Middleware execution order is reverse addition order (last added runs
# outermost): CORS -> Metrics -> RateLimit -> Tracing -> app. Metrics
# sits OUTSIDE rate limiting so 429 rejections are recorded/traced
# instead of vanishing from the telemetry they exist to explain.
# Tracing is a no-op unless PALIMPSESTO_OTEL_ENABLED and the [otel] extra.
app.add_middleware(TracingMiddleware)

# Per-client limiting; passes through untouched while disabled (default).
app.add_middleware(RateLimitMiddleware)

# Recording is always on; only the /metrics exposition endpoint is gated.
app.add_middleware(MetricsMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,  # `PALIMPSESTO_CORS_ORIGINS`; restrict in production
    allow_credentials="*" not in settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Resource routes only: authenticate, then enforce the endpoint's minimum
# role (fail-closed -- see palimpsesto.api.rbac). The infra endpoints below
# are defined directly on the app and stay unauthenticated by design.
app.include_router(api_router, dependencies=[Depends(enforce_endpoint_role)])

# Unauthenticated static UI shell (no data; API calls still require auth).
app.include_router(ui_router)


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Report liveness, probing the database without ever failing the probe.

    Returns:
        HTTP 200 always, with ``database="connected"`` when ``SELECT 1``
        succeeds and ``database="unavailable"`` (still 200) when it does
        not. Liveness answers "is the process up", so a database outage
        must not make orchestrators kill an otherwise healthy process;
        readiness (below) carries the fail-traffic signal instead.
        Connection details are logged server-side only.
    """
    try:
        async with db.session() as session:
            await session.execute(text("SELECT 1"))
        return {
            "status": "healthy",
            "version": __version__,
            "database": "connected",
        }
    except Exception:
        # Liveness must not fail the process; details stay in logs.
        logger.exception("Health check database error")
        return {
            "status": "unhealthy",
            "version": __version__,
            "database": "unavailable",
        }


@app.get("/ready")
async def readiness_check() -> Response:
    """Report readiness for traffic (200) or its absence (503).

    Returns:
        ``200 {"status": "ready", "database": "connected"}`` when the
        database probe succeeds, otherwise
        ``503 {"status": "not_ready", "database": "unavailable"}``.
        Like ``/health`` this route is unauthenticated and exempt from
        rate limiting, so probes work during dependency outages.
    """
    try:
        async with db.session() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Readiness check failed")
        return JSONResponse(
            status_code=503, content={"status": "not_ready", "database": "unavailable"}
        )
    return JSONResponse(status_code=200, content={"status": "ready", "database": "connected"})


@app.get("/metrics")
async def metrics_endpoint(
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> Response:
    """Expose Prometheus text metrics, or hide the route entirely.

    Args:
        authorization: Raw ``Authorization`` header; a ``Bearer``
            credential may present the metrics key.
        x_api_key: Raw ``X-API-Key`` header, an alternative way to
            present the metrics key.

    Returns:
        The rendered text exposition when
        ``PALIMPSESTO_METRICS_ENABLED=true``; otherwise 404, so the
        endpoint is indistinguishable from an unknown route. When
        ``PALIMPSESTO_METRICS_API_KEY`` is set, only a matching
        ``Bearer``/``X-API-Key`` credential (constant-time compared)
        is served; scrapers carry no tenant credentials, so enabling
        it publishes traffic patterns and it belongs on a
        trusted/internal network only.

    Raises:
        HTTPException: 404 when metrics exposition is disabled, or 401
            when a metrics key is configured but the presented
            credential is missing or does not match.
    """
    if not settings.metrics_enabled:
        raise HTTPException(status_code=404, detail="Not Found")
    expected = settings.metrics_api_key
    if expected:
        bearer_token = ""
        if authorization and authorization.lower().startswith("bearer "):
            bearer_token = authorization[7:].strip()

        def _key_matches(provided: str) -> bool:
            """Constant-time metrics-key check tolerating non-ASCII."""
            # Hash both sides: compare_digest on str raises TypeError
            # for non-ASCII credentials (latin-1 header bytes), which
            # turned garbage keys into 500s instead of 401s.
            if not provided:
                return False
            return secrets.compare_digest(
                hashlib.sha256(provided.encode("utf-8")).digest(),
                hashlib.sha256(expected.encode("utf-8")).digest(),
            )

        bearer_match = _key_matches(bearer_token)
        header_match = _key_matches(x_api_key or "")
        if not (bearer_match or header_match):
            raise HTTPException(
                status_code=401,
                detail="unauthorized",
                headers={"WWW-Authenticate": "Bearer"},
            )
    return Response(content=render(), media_type="text/plain; version=0.0.4")


@app.get("/")
async def root() -> dict[str, str]:
    """Return service identity (name, version, docs pointer).

    Returns:
        A static metadata payload; no database access and no
        authentication, so it also serves as a bare "process is up"
        signal outside the API router.
    """
    return {
        "name": "Palimpsesto",
        "version": __version__,
        "description": "Base de conhecimento com memória temporal",
        "docs": "/docs",
    }

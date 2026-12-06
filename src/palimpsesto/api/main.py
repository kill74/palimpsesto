"""FastAPI application for Palimpsesto."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from palimpsesto import __version__
from palimpsesto.api.metrics import MetricsMiddleware, render
from palimpsesto.api.ratelimit import RateLimitMiddleware
from palimpsesto.api.rbac import enforce_endpoint_role
from palimpsesto.api.routes import api_router
from palimpsesto.config import settings
from palimpsesto.db.session import db, verify_rls_binding
from palimpsesto.observability import TracingMiddleware, configure_tracing

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan manager."""
    from palimpsesto.log_config import configure_logging

    configure_logging()
    configure_tracing()
    logger.info("Starting Palimpsesto API")
    try:
        # Test database connection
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

    try:
        yield
    finally:
        # Runs even if the app is cancelled during shutdown.
        logger.info("Shutting down Palimpsesto API")
        await db.close()


# Create FastAPI app
_is_production = settings.environment.lower() == "production"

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

# Tracing (no-op unless PALIMPSESTO_OTEL_ENABLED and the [otel] extra)
app.add_middleware(TracingMiddleware)

# Metrics recording (exposition gated by PALIMPSESTO_METRICS_ENABLED; default off)
app.add_middleware(MetricsMiddleware)

# WP2.2 rate limiting (config-gated PALIMPSESTO_RATE_LIMIT_ENABLED; default off)
app.add_middleware(RateLimitMiddleware)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,  # `PALIMPSESTO_CORS_ORIGINS`; restrict in production
    allow_credentials="*" not in settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API routes: authenticate then enforce the endpoint's minimum role
# (fail-closed — see palimpsesto.api.rbac). /health and / stay unauthenticated.
app.include_router(api_router, dependencies=[Depends(enforce_endpoint_role)])


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Liveness endpoint (always answers; DB status reported, never 5xx)."""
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
    """Readiness endpoint: 200 when the DB is reachable, 503 otherwise."""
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
async def metrics_endpoint() -> Response:
    """Prometheus text exposition; 404 unless `PALIMPSESTO_METRICS_ENABLED=true`."""
    if not settings.metrics_enabled:
        raise HTTPException(status_code=404, detail="Not Found")
    return Response(content=render(), media_type="text/plain; version=0.0.4")


@app.get("/")
async def root() -> dict[str, str]:
    """Root endpoint."""
    return {
        "name": "Palimpsesto",
        "version": __version__,
        "description": "Base de conhecimento com memória temporal",
        "docs": "/docs",
    }

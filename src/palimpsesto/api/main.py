"""FastAPI application for Palimpsesto."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from palimpsesto import __version__
from palimpsesto.api.ratelimit import RateLimitMiddleware
from palimpsesto.api.rbac import enforce_endpoint_role
from palimpsesto.api.routes import api_router
from palimpsesto.config import settings
from palimpsesto.db.session import db, verify_rls_binding

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan manager."""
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

    yield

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

# Add CORS middleware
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
    """Health check endpoint."""
    try:
        async with db.session() as session:
            await session.execute(text("SELECT 1"))
        return {
            "status": "healthy",
            "version": __version__,
            "database": "connected",
        }
    except Exception as e:
        return {
            "status": "unhealthy",
            "version": __version__,
            "database": f"error: {str(e)}",
        }


@app.get("/")
async def root() -> dict[str, str]:
    """Root endpoint."""
    return {
        "name": "Palimpsesto",
        "version": __version__,
        "description": "Base de conhecimento com memória temporal",
        "docs": "/docs",
    }

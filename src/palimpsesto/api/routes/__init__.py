"""API routes."""

from fastapi import APIRouter

from palimpsesto.api.routes import (
    admin_data,
    admin_sharepoint,
    ask,
    contradictions,
    diff,
    documents,
    search,
    supersedes,
)

# Create main router
api_router = APIRouter()

# Include all sub-routers
api_router.include_router(documents.router)
api_router.include_router(search.router)
api_router.include_router(ask.router)
api_router.include_router(diff.router)
api_router.include_router(contradictions.router)
api_router.include_router(supersedes.router)
api_router.include_router(admin_data.router)
api_router.include_router(admin_sharepoint.router)

__all__ = ["api_router"]

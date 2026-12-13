"""Route aggregator for the REST API.

This module only composes the per-resource sub-routers into ``api_router``;
it applies no authentication or authorization itself. Those are attached
exactly once, at application inclusion time in ``palimpsesto.api.main``,
where ``api_router`` is mounted behind ``enforce_endpoint_role`` (which in
turn depends on ``auth_context``). Mounting ``api_router`` elsewhere without
that dependency would silently bypass authentication, role enforcement, and
the ``request.state.principal`` that tenant-scoped sessions rely on.
"""

from fastapi import APIRouter

from palimpsesto.api.routes import (
    admin_data,
    admin_sharepoint,
    ask,
    contradictions,
    diff,
    documents,
    evidence,
    search,
    supersedes,
    timeline,
)

# Aggregate router; authN/authZ are attached when this is mounted in main.py.
api_router = APIRouter()
api_router.include_router(documents.router)
api_router.include_router(search.router)
api_router.include_router(ask.router)
api_router.include_router(diff.router)
api_router.include_router(contradictions.router)
api_router.include_router(supersedes.router)
api_router.include_router(timeline.router)
api_router.include_router(evidence.router)
api_router.include_router(admin_data.router)
api_router.include_router(admin_sharepoint.router)

__all__ = ["api_router"]

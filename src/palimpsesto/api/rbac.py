"""Endpoint authorization: central registry of minimum roles, fail-closed.

Authorization is deliberately centralized here instead of scattered
``checker`` calls in handlers, for two reasons:

- The security decision for every endpoint is auditable in one table.
  Roles are ordered admin > editor > reader and mapped explicitly per
  endpoint: reads and read-only computation (search/ask/diff) are
  ``reader``, ingestion and contradiction review are ``editor``, and
  destructive or data-lifecycle operations are ``admin``.
- Fail-closed by default: an endpoint missing from ``ENDPOINT_ROLES``
  is denied *even for admins*. A new route therefore cannot ship
  without an explicit role decision -- forgetting to register it is a
  visible 403 in development (and a failing coverage test), never a
  silently public endpoint. ``tests/test_rbac.py`` asserts the registry
  covers the full OpenAPI route list.

Authentication (401) always precedes authorization (403): this module
depends on ``auth_context``, so an unauthenticated request to an
unregistered endpoint still gets 401, and an authenticated but
under-privileged one gets the generic 403 ``forbidden``. Denials log
only the principal subject, required role, method, and path template --
never credentials or claims.
"""

from __future__ import annotations

import logging

from fastapi import Depends, HTTPException, Request

from palimpsesto.api.auth import Principal, Role, auth_context

logger = logging.getLogger(__name__)

# (HTTP method, OpenAPI path template) -> minimum role. Keys must use
# path *templates* (``/documents/{document_id}``), never concrete URLs,
# because enforcement matches on the matched route's template.
ENDPOINT_ROLES: dict[tuple[str, str], Role] = {
    # documents: create/ingest = editor, reads = reader, delete = admin
    ("POST", "/documents"): Role.EDITOR,
    ("GET", "/documents"): Role.READER,
    ("GET", "/documents/{document_id}"): Role.READER,
    ("POST", "/documents/{document_id}/versions"): Role.EDITOR,
    ("POST", "/documents/{document_id}/versions/upload"): Role.EDITOR,
    ("GET", "/documents/{document_id}/versions"): Role.READER,
    ("GET", "/documents/{document_id}/versions/{version_id}"): Role.READER,
    ("GET", "/documents/{document_id}/timeline"): Role.READER,
    # version lifecycle: revoke/reactivate mutate retrieval-visible state
    ("POST", "/documents/{document_id}/versions/{version_id}/revoke"): Role.EDITOR,
    ("POST", "/documents/{document_id}/versions/{version_id}/reactivate"): Role.EDITOR,
    ("DELETE", "/documents/{document_id}"): Role.ADMIN,
    # query endpoints (read-only computation counts as reading)
    ("GET", "/search"): Role.READER,
    ("POST", "/ask"): Role.READER,
    ("POST", "/evidence"): Role.READER,
    ("GET", "/diff"): Role.READER,
    ("POST", "/diff"): Role.READER,
    ("GET", "/supersedes/suggestions"): Role.READER,
    # contradictions: read = reader, review/transition = editor, delete = admin
    ("GET", "/contradictions"): Role.READER,
    ("GET", "/contradictions/{contradiction_id}"): Role.READER,
    ("PATCH", "/contradictions/{contradiction_id}"): Role.EDITOR,
    ("DELETE", "/contradictions/{contradiction_id}"): Role.ADMIN,
    # data lifecycle: admin only (destructive, audited)
    ("POST", "/admin/data/export"): Role.ADMIN,
    ("POST", "/admin/data/erase"): Role.ADMIN,
    ("POST", "/admin/data/retention"): Role.ADMIN,
    ("POST", "/admin/sharepoint/sync"): Role.ADMIN,
}


def required_role(method: str, path: str | None) -> Role | None:
    """Look up the minimum role for one endpoint.

    Args:
        method: HTTP method, case-insensitive. ``HEAD`` is normalized
            to ``GET`` because Starlette serves HEAD on GET routes and
            the registry keys those as GET.
        path: OpenAPI path template of the matched route (e.g.
            ``/documents/{document_id}``), or None when routing did not
            match any route.

    Returns:
        The minimum role, or None for an unregistered endpoint --
        including a missing path -- which callers must treat as deny.
    """
    if path is None:
        return None
    normalized_method = "GET" if method.upper() == "HEAD" else method.upper()
    return ENDPOINT_ROLES.get((normalized_method, path))


async def enforce_endpoint_role(
    request: Request,
    principal: Principal = Depends(auth_context),
) -> None:
    """Enforce the registry role for the matched route (router-level authZ).

    Authentication happens in the ``auth_context`` sub-dependency, so a
    401 is raised before this body runs; this function only answers
    "may this already-identified principal call this endpoint". The
    decision is fail-closed on both failure paths: an unregistered
    (method, template) pair denies even admins, and a role below the
    registered minimum denies regardless of tenant.

    Args:
        request: Current request; the matched route template and method
            are read from ``request.scope``. A request with no matched
            route resolves to no path and is denied as unregistered.
        principal: Authenticated principal injected by ``auth_context``.

    Raises:
        HTTPException: 403 ``forbidden`` when the endpoint is
            unregistered or the principal lacks the required role.
            Denials are logged with subject/method/template only --
            never tokens, keys, or claims.
    """
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    required = required_role(request.method, path)

    if required is None:
        logger.warning("rbac denied: unregistered endpoint method=%s path=%s", request.method, path)
        raise HTTPException(status_code=403, detail="forbidden")

    if not principal.has_role(required):
        logger.warning(
            "rbac denied: subject=%s needs=%s method=%s path=%s",
            principal.subject,
            required.value,
            request.method,
            path,
        )
        raise HTTPException(status_code=403, detail="forbidden")


__all__ = ["ENDPOINT_ROLES", "enforce_endpoint_role", "required_role"]

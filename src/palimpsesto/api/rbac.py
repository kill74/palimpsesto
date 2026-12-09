"""RBAC: central endpoint -> minimum role registry + enforcement (WP1 authZ).

Roles are ordered admin > editor > reader and mapped EXPLICITLY per
endpoint (ingest = editor+, query = reader+, destructive/admin ops =
admin). Enforcement is fail-closed: an endpoint that is not in the
registry is denied even for admins, so a new endpoint cannot ship
without an explicit role decision. `tests/test_rbac.py` asserts the
registry covers the full OpenAPI route list.
"""

from __future__ import annotations

import logging

from fastapi import Depends, HTTPException, Request

from palimpsesto.api.auth import Principal, Role, auth_context

logger = logging.getLogger(__name__)

# (HTTP method, OpenAPI path template) -> minimum role.
ENDPOINT_ROLES: dict[tuple[str, str], Role] = {
    # documents: create/ingest = editor, reads = reader, delete = admin
    ("POST", "/documents"): Role.EDITOR,
    ("GET", "/documents"): Role.READER,
    ("GET", "/documents/{document_id}"): Role.READER,
    ("POST", "/documents/{document_id}/versions"): Role.EDITOR,
    ("GET", "/documents/{document_id}/versions"): Role.READER,
    ("GET", "/documents/{document_id}/versions/{version_id}"): Role.READER,
    ("DELETE", "/documents/{document_id}"): Role.ADMIN,
    # query endpoints (read-only computation counts as reading)
    ("GET", "/search"): Role.READER,
    ("POST", "/ask"): Role.READER,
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
    """Minimum role for (method, path); None = unregistered (deny).

    HEAD maps to GET (Starlette serves HEAD on GET routes).
    """
    if path is None:
        return None
    normalized_method = "GET" if method.upper() == "HEAD" else method.upper()
    return ENDPOINT_ROLES.get((normalized_method, path))


async def enforce_endpoint_role(
    request: Request,
    principal: Principal = Depends(auth_context),
) -> None:
    """Router-level authZ: authenticate (sub-dependency) then check the role.

    Fail-closed on unregistered endpoints. Logs the principal SUBJECT and
    reason only — never tokens, keys or full claims.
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

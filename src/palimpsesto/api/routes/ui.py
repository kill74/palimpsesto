"""Static single-page web interface (``GET /ui``, unauthenticated shell).

The page itself is a fixed HTML/CSS/JS shell with no data, so -- like
``/``, ``/health`` and ``/ready`` in ``palimpsesto.api.main`` -- it is
mounted directly on the app, outside ``api_router``: no authentication,
no RBAC registry entry, and hidden from the OpenAPI schema
(``include_in_schema=False``). Every API call the page makes still goes
through the normal authenticated endpoints; the user may enter an API
key (or OIDC bearer token) in the page, which is then sent as both
``X-API-Key`` and ``Authorization: Bearer`` and never leaves the
browser except to this API.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["ui"])

# ``routes/ui.py`` -> ``palimpsesto/ui/index.html`` in both the source
# tree (``src/palimpsesto/...``) and the installed wheel layout.
_INDEX_PATH = Path(__file__).resolve().parents[2] / "ui" / "index.html"


@router.get("/ui", include_in_schema=False)
@router.get("/ui/", include_in_schema=False)
async def ui() -> HTMLResponse:
    """Serve the static Palimpsesto web interface.

    Returns:
        The ``index.html`` single-page UI (inline CSS and JavaScript,
        no external requests) with an HTML content type.
    """
    return HTMLResponse(content=_INDEX_PATH.read_text(encoding="utf-8"))

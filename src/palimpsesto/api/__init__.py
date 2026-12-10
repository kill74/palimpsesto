"""HTTP API package.

Importing this package builds the FastAPI application in
``palimpsesto.api.main`` (middleware, routers, settings snapshot) as a side
effect, so ``from palimpsesto.api import app`` is the ASGI entry point used
by uvicorn. Prefer importing submodules (``palimpsesto.api.auth``,
``palimpsesto.api.rbac``, ...) directly when only helpers are needed, to
avoid coupling import-time application construction to unrelated callers.
"""

from palimpsesto.api.main import app

__all__ = ["app"]

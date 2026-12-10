"""CLI package: re-exports the Typer `app` from `palimpsesto.cli.main`.

Command surface, exit codes, tenant-session defaults, and dry-run
semantics are documented in `palimpsesto.cli.main`.
"""

from palimpsesto.cli.main import app

__all__ = ["app"]

"""Palimpsesto - knowledge base with temporal memory for versioned documents.

This package root is the single source of truth for the version string:
``pyproject.toml`` configures hatch to read ``__version__`` from here, so
publishing a release means bumping only this literal.

Importing this package has one deliberate side effect: it imports (and
therefore constructs) ``palimpsesto.config.settings`` for re-export.
Settings construction validates the environment fail-fast and creates the
configured data directory (see ``palimpsesto.config``), so merely importing
``palimpsesto`` can raise on an invalid/unsafe configuration or unwritable
data directory. That is intentional — misconfiguration should surface at
import/startup, not at the first request.
"""

__version__ = "0.4.0"

from palimpsesto.config import Settings, settings

__all__ = ["Settings", "settings", "__version__"]

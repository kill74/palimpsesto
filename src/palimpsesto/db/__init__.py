"""Database package: ORM models and the tenant-scoped session factory.

Re-exports the core model classes plus ``Database``/``db``/``get_db`` so
callers can ``from palimpsesto.db import Document, db``. Two models are
deliberately not re-exported here and are imported from
``palimpsesto.db.models`` directly by their owners: ``AuditLog``
(data-lifecycle) and ``SharePointSyncState`` (SharePoint connector), which
keeps this package's surface to the tables every subsystem shares.

Importing this package also constructs the process-wide ``db`` engine
(see ``palimpsesto.db.session``); connections are established lazily by
SQLAlchemy, so import does not open sockets.
"""

from palimpsesto.db.models import (
    Base,
    Chunk,
    Contradiction,
    ContradictionStatus,
    Document,
    DocumentVersion,
    EvalRun,
    VersionStatus,
)
from palimpsesto.db.session import Database, db, get_db

__all__ = [
    "Base",
    "Chunk",
    "Contradiction",
    "ContradictionStatus",
    "Database",
    "Document",
    "DocumentVersion",
    "EvalRun",
    "VersionStatus",
    "db",
    "get_db",
]

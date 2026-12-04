"""Database connection and session management with tenant scoping (WP1).

The session layer is the single place where tenant isolation is injected:

- `Database.session(tenant_id=...)` stores the tenant in `session.info`.
- A global `do_orm_execute` listener adds `with_loader_criteria(tenant_id)`
  to EVERY ORM SELECT executed on a session that carries a tenant — route
  handlers never add tenant filters themselves.
- A global `before_flush` listener fills `tenant_id` on inserts.

Raw `text()` SQL bypasses ORM criteria by construction: callers must bind
the tenant explicitly (`retrieval/temporal.py`); a static test
(`tests/test_tenant_scoping.py`) fails if raw SQL touches tenant tables
without a `tenant_id` clause.

Sessions created outside `Database.session()` (unit-test sessionmakers)
carry no tenant in `session.info` and are therefore unscoped — used only
by hermetic tests.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Request
from sqlalchemy import create_engine, event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.sql.selectable import Select

from palimpsesto.config import settings
from palimpsesto.db.models import Base

# ---------------------------------------------------------------------------
# Tenant scoping events (registered once, globally, on Session)
# ---------------------------------------------------------------------------


def _session_tenant(session: Session) -> str | None:
    """Tenant bound to this session, or None for unscoped (test) sessions."""
    value = session.info.get("tenant_id")
    return value if isinstance(value, str) else None


def _tenant_scope_selects(execute_state: ORMExecuteState) -> None:
    """Inject `tenant_id = :tenant` into every ORM SELECT on a scoped session.

    Applies to all SELECT statements (entity, column and relationship
    loads); duplicate criteria are plain ANDs. Core/`text()` statements are
    not `Select` instances and are skipped — see the static guard test.
    """
    tenant = _session_tenant(execute_state.session)
    if tenant is None or not execute_state.is_select:
        return

    statement = execute_state.statement
    if not isinstance(statement, Select):
        return

    # Entities in this statement that carry a tenant column.
    entities: dict[Any, None] = {}
    for description in statement.column_descriptions:
        entity = description.get("entity")
        if entity is None or not hasattr(entity, "__table__"):
            continue
        if "tenant_id" in entity.__table__.columns:
            entities[entity] = None

    if not entities:
        return

    def _criteria(cls: Any) -> Any:
        return cls.tenant_id == tenant

    criteria = [
        with_loader_criteria(entity, _criteria, include_aliases=True) for entity in entities
    ]
    execute_state.statement = statement.options(*criteria)


def _tenant_fill_inserts(session: Session, _flush_context: Any, _instances: Any) -> None:
    """Set `tenant_id` on newly inserted tenant-scoped rows."""
    tenant = _session_tenant(session)
    if tenant is None:
        return

    for obj in session.new:
        table = getattr(obj, "__table__", None)
        if table is None or "tenant_id" not in table.columns:
            continue  # e.g. eval_runs (global) has no tenant column
        if getattr(obj, "tenant_id", None) is None:
            obj.tenant_id = tenant


event.listen(Session, "do_orm_execute", _tenant_scope_selects)
event.listen(Session, "before_flush", _tenant_fill_inserts)


class Database:
    """Database connection manager."""

    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url or settings.database_url
        self.engine: AsyncEngine = create_async_engine(
            self.database_url,
            echo=False,
            pool_size=20,
            max_overflow=10,
            pool_pre_ping=True,
        )
        self.session_factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    @asynccontextmanager
    async def session(self, tenant_id: str | None = None) -> AsyncGenerator[AsyncSession, None]:
        """Create a new database session scoped to `tenant_id`.

        Defaults to `settings.default_tenant` so CLI/benchmark/maintenance
        paths keep working without a principal.
        """
        async with self.session_factory() as session:
            session.info["tenant_id"] = tenant_id or settings.default_tenant
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def create_all(self) -> None:
        """Create all tables."""
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def drop_all(self) -> None:
        """Drop all tables."""
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)

    async def close(self) -> None:
        """Close database connections."""
        await self.engine.dispose()


# Global database instance
db = Database()


def _principal_tenant(request: Request) -> str:
    """Tenant for this request: principal's tenant, else the default tenant."""
    principal = getattr(request.state, "principal", None)
    tenant = getattr(principal, "tenant_id", None)
    return tenant if isinstance(tenant, str) else settings.default_tenant


def raw_tenant_params(session: AsyncSession) -> dict[str, Any]:
    """Bound tenant parameter for raw `text()` SQL.

    Raw queries write the static guard clause
    `AND <alias>.tenant_id = COALESCE(:tenant_id, <alias>.tenant_id)`
    directly in the SQL text — never interpolated, so there is no injection
    surface and no string-built SQL for bandit (B608) to flag. The COALESCE
    form is also the only variant Postgres accepts: an untyped `:tenant_id`
    used with `IS NULL` fails server-side type inference
    (AmbiguousParameterError, verified against psql PREPARE). This helper
    supplies only the bound VALUE: the session's tenant, or NULL for
    unscoped (hermetic test) sessions, which makes the clause a no-op.
    Guarded by `tests/test_tenant_scoping.py`.
    """
    tenant = session.info.get("tenant_id")
    return {"tenant_id": tenant if isinstance(tenant, str) else None}


async def get_db(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: session scoped to the request principal's tenant.

    `auth_context` (router-level) runs before route dependencies, so
    `request.state.principal` is already set when this executes.
    """
    async with db.session(tenant_id=_principal_tenant(request)) as session:
        yield session


def get_sync_engine(database_url: str | None = None) -> object:
    """Get a synchronous engine for Alembic migrations."""
    url = database_url or settings.database_url
    # Convert async URL to sync for Alembic
    sync_url = url.replace("+asyncpg", "").replace("+psycopg2", "")
    return create_engine(sync_url, pool_pre_ping=True)

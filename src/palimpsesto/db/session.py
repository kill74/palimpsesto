"""Database connection and session management with tenant scoping (WP1).

The session layer is the single place where tenant isolation is injected:

- `Database.session(tenant_id=...)` stores the tenant in `session.info`.
- A global `do_orm_execute` listener adds `with_loader_criteria(tenant_id)`
  to EVERY ORM SELECT executed on a session that carries a tenant — route
  handlers never add tenant filters themselves.
- A global `before_flush` listener fills `tenant_id` on inserts.
- On PostgreSQL it also binds the transaction-scoped `app.tenant_id` GUC
  read by the `tenant_isolation` row-level-security policies (migration
  004_rls) — the database-level third layer, active even for raw SQL.

Raw `text()` SQL bypasses ORM criteria by construction: callers must bind
the tenant explicitly (`retrieval/temporal.py`); a static test
(`tests/test_tenant_scoping.py`) fails if raw SQL touches tenant tables
without a `tenant_id` clause. RLS covers the same gap at the database.

Sessions created outside `Database.session()` (unit-test sessionmakers)
carry no tenant in `session.info` and are therefore unscoped — used only
by hermetic tests (SQLite has no RLS, so layer 3 does not exist there).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Request
from sqlalchemy import create_engine, event, func, select, text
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

audit_logger = logging.getLogger("palimpsesto.audit")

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
        """ORM filter `tenant_id == <session tenant>`."""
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


def _is_sqlite_url(url: str) -> bool:
    """True for SQLite URLs (which use StaticPool, not QueuePool sizing)."""
    return url.startswith("sqlite")


class Database:
    """Database connection manager."""

    def __init__(self, database_url: str | None = None) -> None:
        """Create an async engine + session factory; defaults to `settings.database_url`."""
        self.database_url = database_url or settings.database_url
        # QueuePool kwargs are invalid for SQLite (StaticPool); Postgres
        # keeps its pool sizing. asyncpg + SQLAlchemy also recommend
        # pool_pre_ping to shed stale connections.
        pool_kwargs: dict[str, Any] = (
            {} if _is_sqlite_url(self.database_url) else {"pool_size": 20, "max_overflow": 10}
        )
        self.engine: AsyncEngine = create_async_engine(
            self.database_url,
            echo=False,
            pool_pre_ping=True,
            **pool_kwargs,
        )
        self.session_factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        # Layer 3 (RLS) is a Postgres feature; SQLite — used by hermetic
        # tests — has no policies, so the GUC is only bound on Postgres.
        self.rls_dialect = self.engine.dialect.name == "postgresql"

    @asynccontextmanager
    async def session(self, tenant_id: str | None = None) -> AsyncGenerator[AsyncSession, None]:
        """Create a new database session scoped to `tenant_id`.

        Defaults to `settings.default_tenant` so CLI/benchmark/maintenance
        paths keep working without a principal. On PostgreSQL the tenant is
        also bound as the transaction-scoped `app.tenant_id` GUC read by the
        RLS policies (migration 004_rls).
        """
        async with self.session_factory() as session:
            tenant = tenant_id or settings.default_tenant
            session.info["tenant_id"] = tenant
            if self.rls_dialect:
                await _bind_rls_tenant(session, tenant)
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


async def _bind_rls_tenant(session: AsyncSession, tenant: str) -> None:
    """Set `app.tenant_id` for the current transaction (Postgres RLS).

    `set_config(..., is_local=true)` is transaction-scoped: the value dies
    with the transaction, so a pooled connection can never leak a tenant
    into the next borrower. Bound as a parameter — never interpolated.
    """
    await session.execute(select(func.set_config("app.tenant_id", tenant, True)))


async def set_rls_bypass(session: AsyncSession, *, actor: str, reason: str) -> None:
    """Explicit, audited RLS bypass for migrations/admin paths.

    Bypass is NOT a GUC: it is membership of the `rls_bypass` role, which
    cannot be self-granted. This helper refuses unless the current role is
    already a member (e.g. `migrator`), and emits an audit record (logger
    `palimpsesto.audit`) capturing who is bypassing and why. It performs
    no privilege change. App code never calls this; migrations use a
    `migrator` connection (see `alembic/env.py`).
    """
    member = (
        await session.execute(text("SELECT pg_has_role(current_user, 'rls_bypass', 'MEMBER')"))
    ).scalar()
    if not member:
        raise RuntimeError(
            "RLS bypass refused: current role is not a member of `rls_bypass`; "
            "connect with `migrator`/admin and call set_rls_bypass explicitly"
        )
    audit_logger.warning(
        "RLS BYPASS actor=%s reason=%s", actor, reason, extra={"audit": True, "actor": actor}
    )


async def verify_rls_binding(session: AsyncSession) -> None:
    """Fail fast if RLS would not actually bind this connection (WP1).

    Called at startup when `PALIMPSESTO_REQUIRE_RLS=true`:

    - a superuser or BYPASSRLS role ignores policies even with FORCE —
      exactly the docker/CI `POSTGRES_USER` default, so an accidental
      superuser deployment must not slip through;
    - missing `tenant_isolation` policies mean migration 004_rls has not
      been applied to this database.

    Raises `RuntimeError` with an actionable message; never logs and
    continues (fail-fast, no suppressed errors).
    """
    bind = session.sync_session.get_bind()
    if bind.dialect.name != "postgresql":
        raise RuntimeError(
            "PALIMPSESTO_REQUIRE_RLS needs PostgreSQL; "
            f"got dialect {bind.dialect.name!r} (row-level security does not exist there)"
        )

    # app role must NOT ignore RLS nor be able to activate the bypass:
    # rolsuper / rolbypassrls / rls_bypass-membership are all refused.
    rls_bypass_role_exists = (
        await session.execute(
            text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rls_bypass')")
        )
    ).scalar()
    if not rls_bypass_role_exists:
        raise RuntimeError(
            "PALIMPSESTO_REQUIRE_RLS: `rls_bypass` role missing — provision "
            "it (CREATE ROLE rls_bypass NOLOGIN) before enabling RLS"
        )
    bypass = (
        await session.execute(
            text(
                "SELECT rolsuper OR rolbypassrls OR pg_has_role(current_user, 'rls_bypass', 'MEMBER') "
                "FROM pg_roles WHERE rolname = current_user"
            )
        )
    ).scalar()
    if bypass:
        raise RuntimeError(
            "PALIMPSESTO_REQUIRE_RLS: the database role bypasses row-level "
            "security (superuser/BYPASSRLS/rls_bypass member) — tenant "
            "isolation layer 3 would be inert; connect with a regular "
            "non-superuser role outside rls_bypass"
        )

    tenant_tables = {
        name for name, table in Base.metadata.tables.items() if "tenant_id" in table.columns
    }
    covered = {
        row[0]
        for row in (
            await session.execute(
                text(
                    "SELECT tablename FROM pg_policies "
                    "WHERE policyname = 'tenant_isolation' AND schemaname = 'public'"
                )
            )
        ).all()
    }
    missing = sorted(tenant_tables - covered)
    if missing:
        raise RuntimeError(
            "PALIMPSESTO_REQUIRE_RLS: tenant_isolation policies missing on "
            f"{', '.join(missing)} — run `alembic upgrade head` (migration "
            "004_rls) before starting"
        )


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

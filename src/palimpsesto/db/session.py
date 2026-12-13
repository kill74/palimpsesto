"""Database connection and session management with tenant scoping (WP1).

The session layer is the single place where tenant isolation is injected
— three cooperating layers, all driven by the tenant stored in
``session.info["tenant_id"]``:

1. ORM criteria (``do_orm_execute`` listener): adds
   ``with_loader_criteria(tenant_id)`` to EVERY ORM SELECT on a scoped
   session, so route handlers never add tenant filters themselves.
2. Insert fill (``before_flush`` listener): stamps ``tenant_id`` on new
   tenant-scoped rows whose tenant was left unset.
3. PostgreSQL RLS: ``Database.session()`` binds the transaction-scoped
   ``app.tenant_id`` GUC (``set_config(..., is_local=true)``) read by
   the ``tenant_isolation`` policies of migration 004_rls. This third
   layer is active even for raw SQL and even if a bug above is missed.

Transaction contract: ``Database.session()`` commits on clean exit of
the ``async with`` block and rolls back (then re-raises) on *any*
exception, including a failing commit. Code inside the block must
therefore not rely on uncommitted state surviving an exception, and
callers using a bare sessionmaker own commit/rollback themselves.

Raw ``text()`` SQL bypasses ORM criteria by construction: callers must
bind the tenant explicitly via ``raw_tenant_params`` (see its docstring
for why the SQL uses a ``COALESCE`` clause); a static test
(``tests/test_tenant_scoping.py``) fails if raw SQL touches tenant
tables without a ``tenant_id`` clause. RLS covers the same gap at the
database on PostgreSQL.

Failure modes / bypasses, deliberately:

* Sessions created outside ``Database.session()`` (unit-test
  sessionmakers) carry no tenant in ``session.info`` and are therefore
  unscoped — hermetic tests only. SQLite has no RLS, so layer 3 does
  not exist there at all.
* An explicit ``tenant_id`` on a new row that differs from the session
  tenant is overwritten (with a warning) by the insert listener; on
  PostgreSQL the RLS ``WITH CHECK`` clause is the backstop for sessions
  the listener cannot see. Bulk ORM UPDATE/DELETE statements are
  tenant-filtered by the same listener.
* The listeners are registered once, globally, on SQLAlchemy's
  ``Session`` class at import time, so they apply to every session in
  the process that carries a tenant in ``session.info``.
* Importing this module constructs the process-wide ``db`` engine;
  connections open lazily, so import does not touch the network.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager
from typing import Any, cast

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
    """Return the tenant bound to ``session``, or None if unscoped.

    Only a string ``session.info["tenant_id"]`` counts; anything else
    (missing key, wrong type) means "unscoped", which disables all
    three isolation layers — the hermetic-test session shape.

    Args:
        session: The (sync or async-bound) session to inspect.

    Returns:
        The bound tenant id, or None for an unscoped session.
    """
    value = session.info.get("tenant_id")
    return value if isinstance(value, str) else None


def _tenant_tables_by_name(mappers: Iterable[Any]) -> dict[str, Any]:
    """Map table name -> mapped class for mappers whose table carries a tenant.

    Extracted from the SELECT listener so the tenant-less-mapper guard
    stays unit-testable with fakes: every current product table carries
    ``tenant_id`` (migration 013 made ``eval_runs`` the last one), so no
    real mapper exercises the skip branch anymore.

    Args:
        mappers: Mapper-like objects exposing ``local_table`` and ``class_``.

    Returns:
        ``{table_name: mapped_class}`` for tenant-carrying tables only,
        keyed by the table's ``name`` (falling back to ``str(table)``).
    """
    tenant_tables: dict[str, Any] = {}
    for mapper in mappers:
        if "tenant_id" in mapper.local_table.columns:
            table_name: Any = getattr(mapper.local_table, "name", None) or str(mapper.local_table)
            tenant_tables[str(table_name)] = mapper.class_
    return tenant_tables


def _add_tenant_entity(entities: dict[Any, None], entity: Any) -> None:
    """Add ``entity`` to the criteria set when it carries a tenant column.

    Args:
        entities: Ordered-set dict collecting tenant-carrying entities.
        entity: Candidate entity (may be None or a non-mapped object).
    """
    if entity is None or not hasattr(entity, "__table__"):
        return
    if "tenant_id" in entity.__table__.columns:
        entities[entity] = None


def _tenant_scope_selects(execute_state: ORMExecuteState) -> None:
    """Inject `tenant_id = :tenant` into ORM SELECTs and bulk DML.

    This is layer 1 and runs for entity, column and relationship-load
    SELECTs alike (lazy loads are SELECTs too). Entities are collected
    from the statement's ``column_descriptions`` AND from every nested
    ``Select`` reachable by traversal (subquery counts like
    ``select(func.count()).select_from(query.subquery())`` and
    ``exists(...)`` carry their entity only in the inner statement --
    missing those leaked cross-tenant counts on non-RLS backends), then
    de-duplicated (the dict is used as an ordered set), and one loader
    criterion per tenant-carrying entity is attached with
    ``include_aliases=True`` so aliased entities/joins are filtered as
    well. A duplicate criterion (handler already filtered by tenant) is
    harmless — it is just another AND.

    Bulk ORM ``UPDATE``/``DELETE`` statements get the equivalent
    ``WHERE tenant_id = :tenant`` clause on their target table, so a
    future handler using ``delete(Model).where(id=…)`` cannot cross
    tenants on non-RLS connections either.

    Skipped, by design: unscoped sessions, non-``Select`` statements
    (Core ``select(table)`` and ``text()`` — raw SQL must bind the
    tenant explicitly; see ``raw_tenant_params`` and the static guard
    test), and SELECTs touching no tenant table.

    Args:
        execute_state: SQLAlchemy's ORM execute state for the statement
            about to run; its ``statement`` is rewritten in place.
    """
    tenant = _session_tenant(execute_state.session)
    if tenant is None:
        return

    statement = execute_state.statement

    if execute_state.is_update or execute_state.is_delete:
        table = getattr(statement, "table", None)
        columns = getattr(table, "columns", None)
        if columns is not None and "tenant_id" in columns:
            execute_state.statement = cast(Any, statement).where(columns["tenant_id"] == tenant)
        return

    if not execute_state.is_select:
        return

    from sqlalchemy.sql.selectable import CompoundSelect

    if not isinstance(statement, (Select, CompoundSelect)):
        return

    # Entities in this statement (and nested selects) that carry a
    # tenant column.
    from sqlalchemy.sql.visitors import iterate

    entities: dict[Any, None] = {}
    tenant_tables = _tenant_tables_by_name(Base.registry.mappers)

    for element in iterate(statement):
        if isinstance(element, Select):
            for description in element.column_descriptions:
                _add_tenant_entity(entities, description.get("entity"))
        name = getattr(element, "name", None)
        try:
            columns = getattr(element, "columns", None)
        except Exception:  # noqa: BLE001 - scalar selects raise on .columns
            columns = None
        if (
            isinstance(name, str)
            and name in tenant_tables
            and columns is not None
            and "tenant_id" in columns
            and hasattr(element, "c")
        ):
            _add_tenant_entity(entities, tenant_tables[name])

    if not entities:
        return

    def _criteria(cls: Any) -> Any:
        """Build the ORM filter ``tenant_id == <session tenant>`` for ``cls``."""
        return cls.tenant_id == tenant

    criteria = [
        with_loader_criteria(entity, _criteria, include_aliases=True) for entity in entities
    ]
    execute_state.statement = statement.options(*criteria)


def _tenant_fill_inserts(session: Session, _flush_context: Any, _instances: Any) -> None:
    """Stamp the session tenant onto newly inserted tenant-scoped rows.

    Layer 2: pending inserts (``session.new``) with a ``tenant_id``
    column get the session tenant stamped when unset, and overwritten
    (with a warning) when explicitly set to a different tenant — the
    session tenant is authoritative for its own transaction, and RLS
    ``WITH CHECK`` remains the PostgreSQL backstop for unscoped
    sessions. Unscoped sessions and tables without a tenant column
    are skipped (every product table carries one since migration
    013; the guard stays for plain-text/future tables).

    Args:
        session: Session being flushed; its ``info`` carries the tenant.
        _flush_context: SQLAlchemy flush context (unused).
        _instances: SQLAlchemy full-flush instance hint (unused).
    """
    tenant = _session_tenant(session)
    if tenant is None:
        return

    for obj in session.new:
        table = getattr(obj, "__table__", None)
        if table is None or "tenant_id" not in table.columns:
            continue  # table has no tenant_id column (defensive; see docstring)
        current = getattr(obj, "tenant_id", None)
        if current is None:
            obj.tenant_id = tenant
        elif current != tenant:
            # An explicit foreign tenant on a scoped session would land
            # the row in another tenant's scope on non-RLS backends
            # (and fail WITH CHECK on PostgreSQL). Overwrite it: the
            # session tenant is authoritative for its own transaction.
            logging.getLogger(__name__).warning(
                "overwriting explicit tenant_id %r with session tenant %r on insert",
                current,
                tenant,
            )
            obj.tenant_id = tenant


event.listen(Session, "do_orm_execute", _tenant_scope_selects)
event.listen(Session, "before_flush", _tenant_fill_inserts)


def _is_sqlite_url(url: str) -> bool:
    """Return True for SQLite URLs (StaticPool, not QueuePool sizing)."""
    return url.startswith("sqlite")


class Database:
    """Async engine + session factory owning the tenant-session contract.

    ``Database.session()`` is the only supported way to obtain a scoped
    production session; routes and maintenance code go through it (or
    through the ``get_db`` FastAPI dependency built on it).
    """

    def __init__(self, database_url: str | None = None) -> None:
        """Create the async engine and session factory.

        QueuePool sizing (20 + 10 overflow) applies to PostgreSQL only —
        those kwargs are invalid for SQLite's StaticPool. ``expire_on_commit``
        is off so attributes stay readable after commit inside async code
        (expiry would force a lazy refresh, which async sessions forbid
        outside a greenlet context), and ``autoflush`` is off so flushes
        happen only where the code asks for them. ``pool_pre_ping`` sheds
        stale pooled connections before use (asyncpg/SQAlchemy guidance).

        Args:
            database_url: SQLAlchemy async URL; defaults to
                ``settings.database_url`` when None.
        """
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
        if _is_sqlite_url(self.database_url):

            def _enable_sqlite_fk(dbapi_connection: Any, _record: Any) -> None:
                """Enable FK enforcement (off by default in SQLite).

                Core-delete cascades silently orphan child rows without
                it, so erasure on SQLite would leave versions/chunks
                behind after their document row is gone.
                """
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute("PRAGMA foreign_keys=ON")
                finally:
                    cursor.close()

            event.listen(self.engine.sync_engine, "connect", _enable_sqlite_fk)

    @asynccontextmanager
    async def session(self, tenant_id: str | None = None) -> AsyncGenerator[AsyncSession, None]:
        """Yield a tenant-scoped session; commit on success, roll back on error.

        Transaction contract (the reason callers must not manage their
        own boundaries around this context manager): clean exit commits;
        *any* exception escaping the block — including a failed commit —
        rolls the whole transaction back and is re-raised unchanged.
        Writes therefore become durable only when the ``async with``
        block completes, and partially applied multi-statement work is
        never left half-committed by this layer.

        Args:
            tenant_id: Tenant to scope to. ``None`` (or empty string)
                falls back to ``settings.default_tenant`` so
                CLI/benchmark/maintenance paths keep working without a
                principal.

        Yields:
            AsyncSession: Session with the tenant already bound in
            ``session.info`` and, on PostgreSQL, as the ``app.tenant_id``
            GUC read by the RLS policies (migration 004_rls). The GUC is
            bound before the yield so even the first statement in the
            block is already under RLS.

        Raises:
            Exception: Any exception escaping the ``async with`` block
                (or raised by the commit itself) is re-raised unchanged
                after the transaction is rolled back.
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
        """Create all ORM-declared tables (test/dev convenience).

        Note this builds the schema from ``Base.metadata`` only, so
        migration-only objects (RLS policies, the bitemporal exclusion
        constraint, ``btree_gist``) are absent — production databases
        must be built with ``alembic upgrade head`` instead.
        """
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def drop_all(self) -> None:
        """Drop all ORM-declared tables. Destructive; test/dev only."""
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)

    async def close(self) -> None:
        """Dispose the engine's connection pool (call at shutdown)."""
        await self.engine.dispose()


# Process-wide engine, constructed at import (connections stay lazy).
db = Database()


def _principal_tenant(request: Request) -> str:
    """Return the tenant for this request: the principal's, else the default.

    Falls back to ``settings.default_tenant`` when there is no
    authenticated principal or it carries no string tenant — the
    unauthenticated/dev shape, kept working for backwards compatibility.

    Args:
        request: The incoming FastAPI/Starlette request.

    Returns:
        The principal's tenant id, or the configured default tenant.
    """
    principal = getattr(request.state, "principal", None)
    tenant = getattr(principal, "tenant_id", None)
    return tenant if isinstance(tenant, str) else settings.default_tenant


def raw_tenant_params(session: AsyncSession) -> dict[str, Any]:
    """Return the bound tenant parameter for raw ``text()`` SQL.

    Raw queries write the static guard clause
    ``AND <alias>.tenant_id = COALESCE(:tenant_id, <alias>.tenant_id)``
    directly in the SQL text — never interpolated, so there is no
    injection surface and no string-built SQL for bandit (B608) to flag.
    The COALESCE form is also the only variant PostgreSQL accepts: an
    untyped ``:tenant_id`` used with ``IS NULL`` fails server-side type
    inference (AmbiguousParameterError, verified against psql PREPARE),
    and ``:tenant_id IS NULL OR ...`` shapes hit the same problem. This
    helper supplies only the bound VALUE: the session's tenant, or NULL
    for unscoped (hermetic test) sessions, which makes the COALESCE
    clause a no-op (``COALESCE(NULL, col) = col`` is always true) while
    keeping one identical SQL text for scoped and unscoped runs.
    Guarded by ``tests/test_tenant_scoping.py``.

    Args:
        session: Session carrying (or not carrying) a tenant in
            ``session.info``.

    Returns:
        ``{"tenant_id": <tenant or None>}`` suitable for
        ``execute(text(...), raw_tenant_params(session))``.
    """
    tenant = session.info.get("tenant_id")
    return {"tenant_id": tenant if isinstance(tenant, str) else None}


async def _bind_rls_tenant(session: AsyncSession, tenant: str) -> None:
    """Set ``app.tenant_id`` for the current transaction (PostgreSQL RLS).

    ``set_config(..., is_local=true)`` is transaction-scoped: the value
    dies with the transaction, so a pooled connection can never leak a
    tenant into the next borrower. The tenant is bound as a parameter —
    never interpolated into SQL text. Sessions from
    ``Database.session()`` always call this first (PostgreSQL only);
    sessions from bare sessionmakers skip it and rely solely on the ORM
    layers, which is exactly the unscoped test shape.

    Args:
        session: Active session whose transaction should carry the GUC.
        tenant: Tenant id to expose to the RLS policies as
            ``app.tenant_id``.
    """
    await session.execute(select(func.set_config("app.tenant_id", tenant, True)))


async def rebind_rls_tenant(session: AsyncSession) -> None:
    """Re-bind the RLS GUC after a mid-session commit/rollback.

    ``set_config(..., is_local=true)`` dies at transaction end, so any
    caller that commits or rolls back inside a ``Database.session()``
    block (failure-audit paths, routes that end the transaction before
    a long downstream call) silently loses the tenant binding: later
    SELECTs return zero rows and INSERTs fail the RLS check. Call this
    immediately after such a manual commit/rollback on PostgreSQL
    sessions; it is a no-op for SQLite and unscoped sessions.
    """
    sync_session = getattr(session, "sync_session", None)
    if sync_session is None:
        return  # test doubles / non-ORM sessions have no GUC to rebind
    tenant = _session_tenant(sync_session)
    if tenant is None:
        return
    bind = sync_session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return
    await _bind_rls_tenant(session, tenant)


async def set_rls_bypass(session: AsyncSession, *, actor: str, reason: str) -> None:
    """Audit-gate an RLS bypass for migrations/admin paths; change no privileges.

    Bypass is NOT a GUC: it is membership of the ``rls_bypass`` role,
    which cannot be self-granted. This helper therefore performs **no**
    privilege change whatsoever — it refuses to proceed unless the
    current connection role is *already* a member (e.g. ``migrator``,
    whose queries already bypass RLS by virtue of that membership),
    and on success emits an audit record (logger ``palimpsesto.audit``)
    capturing who is bypassing and why, so the bypass is at least
    attributable. App code never calls this; migrations use a
    ``migrator`` connection (see ``alembic/env.py``).

    Args:
        session: Session on a connection whose role may already hold
            ``rls_bypass`` membership.
        actor: Human/automation identity recorded in the audit log.
        reason: Why the bypass is needed, recorded in the audit log.

    Raises:
        RuntimeError: If the current role is not a member of
            ``rls_bypass`` — reconnect with ``migrator``/admin instead
            of escalating here.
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

    Called at startup when ``PALIMPSESTO_REQUIRE_RLS=true``, on a session
    bound to the *application* connection (not a migrator). Checks, in
    order: the dialect is PostgreSQL (RLS does not exist elsewhere); the
    ``rls_bypass`` role was provisioned (migration prerequisite);
    the current role is neither superuser nor BYPASSRLS nor an
    ``rls_bypass`` member — such a role ignores policies even with
    FORCE, which is exactly the docker/CI ``POSTGRES_USER`` default, so
    an accidental superuser deployment must not slip through; and every
    tenant-carrying table in ``Base.metadata`` has a
    ``tenant_isolation`` policy in schema ``public`` (missing policies
    mean migration 004_rls has not been applied to this database).

    Args:
        session: Session on the app-role connection to verify.

    Raises:
        RuntimeError: With an actionable remedy (connect as a regular
            non-superuser role, provision the role, or run
            ``alembic upgrade head``). This function never logs and
            continues — fail-fast with no suppressed errors.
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

    # A policy NAME alone proves nothing: RLS must be ENABLED + FORCED
    # on every tenant table (the owner bypasses unforced RLS), and the
    # policy expression must actually test the app.tenant_id GUC --
    # `USING (true)` under the right name would otherwise pass startup.
    flags = {
        row[0]: (bool(row[1]), bool(row[2]))
        for row in (
            await session.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relname = ANY(:tables)"
                ),
                {"tables": sorted(tenant_tables)},
            )
        ).all()
    }
    not_forced = sorted(
        name
        for name in tenant_tables
        if not (flags.get(name, (False, False))[0] and flags.get(name, (False, False))[1])
    )
    if not_forced:
        raise RuntimeError(
            "PALIMPSESTO_REQUIRE_RLS: row-level security not ENABLED+FORCED on "
            f"{', '.join(not_forced)} — run `alembic upgrade head` before starting"
        )
    policy_rows = (
        await session.execute(
            text(
                "SELECT tablename, policyname, coalesce(qual, ''), coalesce(with_check, '') "
                "FROM pg_policies WHERE schemaname = 'public' AND tablename = ANY(:tables)"
            ),
            {"tables": sorted(tenant_tables)},
        )
    ).all()
    bad_policies = sorted(
        f"{row[0]}({row[1]})"
        for row in policy_rows
        if str(row[1]) != "tenant_isolation"
        or "app.tenant_id" not in str(row[2])
        or (str(row[3]) and "app.tenant_id" not in str(row[3]))
    )
    if bad_policies:
        raise RuntimeError(
            "PALIMPSESTO_REQUIRE_RLS: unexpected or permissive policies on tenant "
            f"tables (extra policies, or qual/with_check not testing the "
            f"app.tenant_id GUC): {', '.join(bad_policies)}"
        )


async def get_db(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """Yield a session scoped to the request principal's tenant (FastAPI dep).

    Ordering invariant: ``auth_context`` (router-level dependency) runs
    before route dependencies, so ``request.state.principal`` is already
    set when this executes; without a principal it falls back to the
    default tenant (``_principal_tenant``). Commit/rollback behaviour is
    inherited from ``Database.session()``: clean handler exit commits,
    an exception rolling back and propagating — handlers must not catch
    exceptions they cannot fully compensate for and expect partial
    writes to survive.

    Args:
        request: The incoming request carrying ``state.principal``.

    Yields:
        AsyncSession: Tenant-scoped session for the handler's lifetime.
    """
    async with db.session(tenant_id=_principal_tenant(request)) as session:
        yield session


def get_sync_engine(database_url: str | None = None) -> object:
    """Return a synchronous engine for Alembic migrations.

    Alembic runs synchronously, so the asyncpg driver suffix is mapped
    to psycopg2 (``+asyncpg`` -> ``+psycopg2``) and a sync engine is
    built for the same database. Other async URLs (e.g.
    ``sqlite+aiosqlite``) are passed through unchanged and will fail in
    SQLAlchemy, which is acceptable because migrations target
    PostgreSQL.

    Args:
        database_url: Async SQLAlchemy URL; defaults to
            ``settings.database_url`` when None.

    Returns:
        A sync SQLAlchemy engine (typed as ``object`` because this
        module otherwise never builds sync engines).
    """
    url = database_url or settings.database_url
    # Convert async URL to sync for Alembic: map asyncpg TO psycopg2
    # explicitly -- a bare postgresql:// URL resolves to psycopg (v3) in
    # SQLAlchemy 2, which this project does not depend on.
    sync_url = url.replace("+asyncpg", "+psycopg2")
    return create_engine(sync_url, pool_pre_ping=True)

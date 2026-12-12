"""Row-level security against real Postgres — tenant isolation layer 3 (fail-closed).

Requires `make up` (Postgres) + `alembic upgrade head`. SKIPPED when
unreachable. **Run as the `app` role** (non-superuser, no BYPASSRLS, NOT
a member of `rls_bypass`) — e.g. `PALIMPSESTO_DATABASE_URL=
postgresql+asyncpg://app:app_dev@localhost:5432/palimpsesto`. The policy
only binds non-superuser roles; RLS policy is what scopes these raw SQL
statements, which carry no tenant clause.

Fail-closed model (migration 004_rls):
- unset/empty `app.tenant_id` GUC -> 0 rows;
- `app.tenant_id = X` -> only tenant X;
- explicit bypass = membership of `rls_bypass` (migrator/admin; NOT app;
  cannot be self-granted); `app.tenant_id` itself is app-managed scope,
  not a security boundary against a compromised app role.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from palimpsesto.db.models import Base
from palimpsesto.db.session import db, set_rls_bypass, verify_rls_binding
from tests.conftest import skip_or_fail_db

pytestmark = pytest.mark.integration

TENANT_TABLES = sorted(
    name for name, table in Base.metadata.tables.items() if "tenant_id" in table.columns
)

MIGRATOR_URL = "postgresql+asyncpg://migrator:migrator_dev@localhost:5432/palimpsesto"


async def _reachable() -> bool:
    try:
        async with db.engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def _app_role_bypasses_rls(session: AsyncSession) -> bool:
    """True if the connected role ignores RLS (superuser/BYPASSRLS/rls_bypass)."""
    bypass = (
        await session.execute(
            text(
                "SELECT rolsuper OR rolbypassrls OR pg_has_role(current_user, 'rls_bypass', 'MEMBER') "
                "FROM pg_roles WHERE rolname = current_user"
            )
        )
    ).scalar()
    return bool(bypass)


async def _seed() -> None:
    """Two tenants, seeded as `migrator` (owns tables + rls_bypass member; no GUC needed)."""
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE documents CASCADE"))
            await conn.execute(
                text(
                    "INSERT INTO documents (title, tenant_id) "
                    "VALUES ('Doc A', 'tenant-a'), ('Doc B', 'tenant-b')"
                )
            )
    finally:
        await engine.dispose()


async def _scalar_count(session: AsyncSession, sql: str) -> int:
    value = (await session.execute(text(sql))).scalar()
    return int(value or 0)


@pytest.fixture
async def pg() -> bool:
    """Skip when Postgres/migration is unavailable; warn if running as a bypass role."""
    if not await _reachable():
        skip_or_fail_db("no real database available")
    async with db.engine.begin() as conn:
        policies = (
            await conn.execute(
                text("SELECT count(*) FROM pg_policies WHERE policyname = 'tenant_isolation'")
            )
        ).scalar()
    if (policies or 0) < len(TENANT_TABLES):
        skip_or_fail_db("migration 004_rls not applied (alembic upgrade head)")
    return True


async def test_tenant_isolation_policy_on_every_tenant_table(pg: bool) -> None:
    """One `tenant_isolation` policy per tenant table, RLS enabled AND forced."""
    async with db.engine.begin() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT tablename FROM pg_policies "
                    "WHERE policyname = 'tenant_isolation' AND schemaname = 'public'"
                )
            )
        ).all()
        forced = (
            await conn.execute(
                text(
                    "SELECT c.relname::text FROM pg_class c "
                    "WHERE c.relrowsecurity AND c.relforcerowsecurity "
                    "AND c.relname::text = ANY(:names)"
                ).bindparams(names=TENANT_TABLES)
            )
        ).all()
    assert sorted(r[0] for r in rows) == TENANT_TABLES
    assert sorted(r[0] for r in forced) == TENANT_TABLES  # FORCE binds owner too


async def test_fail_closed_no_guc_returns_zero_rows(pg: bool) -> None:
    """FAIL-CLOSED: unset OR empty `app.tenant_id` -> no rows, even on a raw connection."""
    await _seed()
    # raw connection, app role, NO app.tenant_id bound at all:
    async with db.engine.connect() as conn:
        count_no_guc = int(
            (await conn.execute(text("SELECT count(*) FROM documents"))).scalar() or 0
        )
        await conn.execute(text("SET app.tenant_id=''"))
        count_empty_guc = int(
            (await conn.execute(text("SELECT count(*) FROM documents"))).scalar() or 0
        )
    assert count_no_guc == 0
    assert count_empty_guc == 0


async def test_scoped_session_sees_only_own_tenant(pg: bool) -> None:
    """With app.tenant_id bound, raw SQL sees only that tenant's rows."""
    await _seed()

    async with db.session(tenant_id="tenant-a") as session:
        count_a = await _scalar_count(session, "SELECT count(*) FROM documents")
    async with db.session(tenant_id="tenant-b") as session:
        count_b = await _scalar_count(session, "SELECT count(*) FROM documents")

    assert (count_a, count_b) == (1, 1)


async def test_guc_is_transaction_scoped_no_leak(pg: bool) -> None:
    """app.tenant_id (LOCAL) dies with the transaction; pooled connections stay clean."""
    await _seed()
    async with db.session(tenant_id="tenant-a") as session:
        assert await _scalar_count(session, "SELECT count(*) FROM documents") == 1
        guc_inside = (
            await session.execute(text("SELECT current_setting('app.tenant_id', true)"))
        ).scalar()
        assert guc_inside == "tenant-a"

    async with db.engine.connect() as conn:
        guc_after = (
            await conn.execute(text("SELECT current_setting('app.tenant_id', true)"))
        ).scalar()
        # a raw connection never sees tenant-a's data again once it has no GUC:
        count_no_guc = int(
            (await conn.execute(text("SELECT count(*) FROM documents"))).scalar() or 0
        )
    assert not guc_after  # unset/empty on a pooled connection — no tenant residue
    assert count_no_guc == 0  # ...and fail-closed


async def test_cross_tenant_write_is_blocked(pg: bool) -> None:
    """USING on UPDATE/DELETE: tenant-a cannot touch tenant-b rows."""
    await _seed()

    async with db.session(tenant_id="tenant-a") as session:
        updated = await session.execute(
            text("UPDATE documents SET title='pwned' WHERE title='Doc B'")
        )
        assert updated.rowcount == 0
        deleted = await session.execute(text("DELETE FROM documents WHERE title='Doc B'"))
        assert deleted.rowcount == 0

    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.connect() as conn:
            intact = int(
                (
                    await conn.execute(text("SELECT count(*) FROM documents WHERE title='Doc B'"))
                ).scalar()
                or 0
            )
    finally:
        await engine.dispose()
    assert intact == 1  # tenant-b row untouched


async def test_insert_with_mismatched_tenant_rejected(pg: bool) -> None:
    """WITH CHECK: a tenant-a session cannot create rows for tenant-b."""
    await _seed()

    with pytest.raises(DBAPIError):
        async with db.session(tenant_id="tenant-a") as session:
            await session.execute(
                text("INSERT INTO documents (title, tenant_id) VALUES ('X', 'tenant-b')")
            )

    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.connect() as conn:
            injected = int(
                (
                    await conn.execute(text("SELECT count(*) FROM documents WHERE title='X'"))
                ).scalar()
                or 0
            )
    finally:
        await engine.dispose()
    assert injected == 0


async def test_rls_bypass_member_sees_all_and_app_cannot_self_grant(pg: bool) -> None:
    """Explicit bypass = `rls_bypass` membership; `app` cannot grant it to itself."""
    await _seed()

    # migrator (member of rls_bypass, no GUC) sees every tenant:
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.connect() as conn:
            count = int((await conn.execute(text("SELECT count(*) FROM documents"))).scalar() or 0)
    finally:
        await engine.dispose()
    assert count == 2

    # app (not a member) cannot grant itself membership. Only meaningful as the
    # `app` role: as a superuser the GRANT would succeed and poison the cluster.
    async with db.session(tenant_id="tenant-a") as session:
        role = (await session.execute(text("SELECT current_user"))).scalar()
        if role != "app":
            pytest.skip("requires the app-role URL (PALIMPSESTO_DATABASE_URL=...app...)")
        with pytest.raises(DBAPIError):
            await session.execute(text("GRANT rls_bypass TO app"))


async def test_set_rls_bypass_audited_and_refused_for_app(pg: bool) -> None:
    """`set_rls_bypass` is explicit + audited; refuses non-members (app)."""
    async with db.session(tenant_id="tenant-a") as session:
        if await _app_role_bypasses_rls(session):
            pytest.skip("connected role already bypasses RLS; run as `app`")
        with pytest.raises(RuntimeError, match="not a member of `rls_bypass`"):
            await set_rls_bypass(session, actor="test", reason="unit check")


async def test_verify_rls_binding_passes_for_app(pg: bool) -> None:
    """The PALIMPSESTO_REQUIRE_RLS startup check passes when RLS truly binds."""
    async with db.session(tenant_id="tenant-a") as session:
        if await _app_role_bypasses_rls(session):
            pytest.skip("connected role bypasses RLS; run as `app`")
        await verify_rls_binding(session)  # no raise


async def test_verify_rls_binding_rejects_bypass_role(pg: bool) -> None:
    """...and fails fast when the connected role ignores RLS (superuser/bypass member)."""
    async with db.session(tenant_id="tenant-a") as session:
        if not await _app_role_bypasses_rls(session):
            pytest.skip("app role is not a superuser/BYPASSRLS/rls_bypass role")
        with pytest.raises(RuntimeError, match="bypasses row-level security"):
            await verify_rls_binding(session)

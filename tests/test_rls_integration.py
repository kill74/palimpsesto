"""Row-level security against real Postgres — tenant isolation layer 3.

Requires `make up` (Postgres) + `alembic upgrade head`; skipped when
unreachable.

The `tenant_isolation` policy only binds non-superuser roles (docker/CI
`POSTGRES_USER` is superuser and ignores RLS even with FORCE), so when
the app role bypasses RLS the test switches to a non-superuser probe
role with `SET ROLE` — the same policy path production uses. When the
app role is already non-superuser (production-like), it is exercised
directly. All statements are raw SQL with no tenant clause: only the
RLS policy can be doing any scoping here.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.db.models import Base
from palimpsesto.db.session import db, verify_rls_binding

pytestmark = pytest.mark.integration

PROBE_ROLE = "palimpsesto_rls_probe"

TENANT_TABLES = sorted(
    name for name, table in Base.metadata.tables.items() if "tenant_id" in table.columns
)


async def _reachable() -> bool:
    try:
        async with db.engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def _seed() -> None:
    """Two tenants, seeded on an unscoped connection (no GUC -> policy no-op)."""
    async with db.engine.begin() as conn:
        await conn.execute(text("TRUNCATE documents CASCADE"))
        await conn.execute(
            text(
                "INSERT INTO documents (title, tenant_id) "
                "VALUES ('Doc A', 'tenant-a'), ('Doc B', 'tenant-b')"
            )
        )


async def _app_role_bypasses_rls(session: AsyncSession) -> bool:
    """True if the connected role ignores RLS (superuser/BYPASSRLS)."""
    bypass = (
        await session.execute(
            text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
        )
    ).scalar()
    return bool(bypass)


async def _bind_probe(session: AsyncSession) -> None:
    """Make RLS bind `session`.

    If the app role itself bypasses RLS, switch to a created-on-the-fly
    non-superuser probe role. SET ROLE is transaction/session-scoped and
    dies with this session.
    """
    if not await _app_role_bypasses_rls(session):
        return  # app role already bound — production-like configuration
    await session.execute(
        text(
            "DO $$ BEGIN "
            f"IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{PROBE_ROLE}') "
            f"THEN CREATE ROLE {PROBE_ROLE}; END IF; "
            "END $$"
        )
    )
    await session.execute(text(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {PROBE_ROLE}"))
    await session.execute(text(f"GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {PROBE_ROLE}"))
    await session.execute(text(f"SET ROLE {PROBE_ROLE}"))


async def _scalar_count(session: AsyncSession, sql: str) -> int:
    value = (await session.execute(text(sql))).scalar()
    return int(value or 0)


@pytest.fixture
async def pg() -> bool:
    """Skip the whole test when Postgres or migration 004_rls is unavailable."""
    if not await _reachable():
        pytest.skip("no real database available")
    async with db.engine.begin() as conn:
        policies = (
            await conn.execute(
                text("SELECT count(*) FROM pg_policies WHERE policyname = 'tenant_isolation'")
            )
        ).scalar()
    if (policies or 0) < len(TENANT_TABLES):
        pytest.skip("migration 004_rls not applied (alembic upgrade head)")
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
                    "SELECT c.relname FROM pg_class c "
                    "WHERE c.relrowsecurity AND c.relforcerowsecurity "
                    "AND c.relname::text = ANY(:names)"
                ).bindparams(names=TENANT_TABLES)
            )
        ).all()
    assert sorted(r[0] for r in rows) == TENANT_TABLES
    # FORCE: the policy binds the table owner too
    assert sorted(r[0] for r in forced) == TENANT_TABLES


async def test_scoped_session_sees_only_own_tenant(pg: bool) -> None:
    """Raw SQL with no tenant clause is scoped purely by the RLS policy."""
    await _seed()

    async with db.session(tenant_id="tenant-a") as session:
        await _bind_probe(session)
        count_a = await _scalar_count(session, "SELECT count(*) FROM documents")
    async with db.session(tenant_id="tenant-b") as session:
        await _bind_probe(session)
        count_b = await _scalar_count(session, "SELECT count(*) FROM documents")
    async with db.engine.connect() as conn:
        await conn.execute(text("RESET ROLE"))  # undo probe SET ROLE from _bind_probe
        count_all = int((await conn.execute(text("SELECT count(*) FROM documents"))).scalar() or 0)

    assert (count_a, count_b, count_all) == (1, 1, 2)


async def test_guc_is_transaction_scoped_no_leak(pg: bool) -> None:
    """app.tenant_id (LOCAL) dies with the transaction; pooled connections stay clean."""
    await _seed()
    async with db.session(tenant_id="tenant-a") as session:
        await _bind_probe(session)
        assert await _scalar_count(session, "SELECT count(*) FROM documents") == 1
        guc_inside = (
            await session.execute(text("SELECT current_setting('app.tenant_id', true)"))
        ).scalar()
        assert guc_inside == "tenant-a"

    async with db.engine.connect() as conn:
        guc_after = (
            await conn.execute(text("SELECT current_setting('app.tenant_id', true)"))
        ).scalar()
        count_all = int((await conn.execute(text("SELECT count(*) FROM documents"))).scalar() or 0)
    assert not guc_after  # unset on a pooled connection — no tenant residue
    assert count_all == 2


async def test_cross_tenant_write_is_blocked(pg: bool) -> None:
    """USING on UPDATE/DELETE: tenant-a cannot touch tenant-b rows; INSERT checked."""
    await _seed()

    async with db.session(tenant_id="tenant-a") as session:
        await _bind_probe(session)
        updated = await session.execute(
            text("UPDATE documents SET title='pwned' WHERE title='Doc B'")
        )
        assert updated.rowcount == 0
        deleted = await session.execute(text("DELETE FROM documents WHERE title='Doc B'"))
        assert deleted.rowcount == 0

    async with db.engine.connect() as conn:
        intact = int(
            (
                await conn.execute(text("SELECT count(*) FROM documents WHERE title='Doc B'"))
            ).scalar()
            or 0
        )
    assert intact == 1  # tenant-b row untouched


async def test_insert_with_mismatched_tenant_rejected(pg: bool) -> None:
    """WITH CHECK: a tenant-a session cannot create rows for tenant-b."""
    await _seed()

    with pytest.raises(DBAPIError):
        async with db.session(tenant_id="tenant-a") as session:
            await _bind_probe(session)
            await session.execute(
                text("INSERT INTO documents (title, tenant_id) VALUES ('X', 'tenant-b')")
            )

    async with db.engine.connect() as conn:
        injected = int(
            (await conn.execute(text("SELECT count(*) FROM documents WHERE title='X'"))).scalar()
            or 0
        )
    assert injected == 0


async def test_verify_rls_binding_passes_under_non_superuser_role(pg: bool) -> None:
    """The PALIMPSESTO_REQUIRE_RLS startup check passes when RLS truly binds."""
    async with db.session(tenant_id="tenant-a") as session:
        await _bind_probe(session)
        await verify_rls_binding(session)  # no raise


async def test_verify_rls_binding_rejects_bypass_role(pg: bool) -> None:
    """...and fails fast when the connected role ignores RLS (superuser)."""
    async with db.session(tenant_id="tenant-a") as session:
        if not await _app_role_bypasses_rls(session):
            pytest.skip("app role is not a superuser/BYPASSRLS role")
        with pytest.raises(RuntimeError, match="bypasses row-level security"):
            await verify_rls_binding(session)

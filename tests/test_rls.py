"""Row-level security wiring — unit tests (no Postgres required).

The end-to-end policy behaviour against real Postgres lives in
`tests/test_rls_integration.py`; this file proves the wiring: the
transaction-scoped `app.tenant_id` GUC, the Postgres-only dialect guard,
and the fail-fast `verify_rls_binding` checks behind
`PALIMPSESTO_REQUIRE_RLS`.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from palimpsesto.config import Settings
from palimpsesto.db.models import Base
from palimpsesto.db.session import Database, _bind_rls_tenant, set_rls_bypass, verify_rls_binding


async def test_bind_rls_tenant_sets_transaction_local_guc() -> None:
    """`app.tenant_id` is set with set_config(..., is_local=true), parameterized."""
    session = AsyncMock()

    await _bind_rls_tenant(session, "acme")

    session.execute.assert_awaited_once()
    statement = session.execute.await_args.args[0]
    compiled = statement.compile(dialect=postgresql.dialect())
    assert "set_config" in str(compiled)
    params = list(compiled.params.values())
    assert "app.tenant_id" in params  # the GUC key
    assert "acme" in params  # bound value — never string-interpolated
    assert True in params  # is_local: transaction-scoped (LOCAL)


async def test_database_session_sqlite_skips_rls() -> None:
    """Non-Postgres dialects have no RLS: no GUC is bound, session still works."""
    db = Database("sqlite+aiosqlite:///:memory:")
    try:
        async with db.session(tenant_id="acme") as session:
            result = await session.execute(text("SELECT 1"))
            assert result.scalar() == 1
            assert session.info["tenant_id"] == "acme"
    finally:
        await db.close()


def _pg_session(*, dialect: str, execute_results: list[Any]) -> AsyncMock:
    """AsyncMock session on `dialect`; `execute` returns `execute_results` in order."""
    session = AsyncMock()
    session.sync_session = MagicMock()
    session.sync_session.get_bind.return_value.dialect.name = dialect
    session.execute.side_effect = execute_results
    return session


def _scalar_result(value: Any) -> MagicMock:
    result = MagicMock()
    result.scalar.return_value = value
    return result


def _all_result(rows: list[tuple[Any, ...]]) -> MagicMock:
    result = MagicMock()
    result.all.return_value = rows
    return result


def _tenant_tables() -> set[str]:
    return {name for name, table in Base.metadata.tables.items() if "tenant_id" in table.columns}


async def test_verify_rls_binding_rejects_non_postgresql() -> None:
    session = _pg_session(dialect="sqlite", execute_results=[])
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        await verify_rls_binding(session)


async def test_verify_rls_binding_rejects_missing_rls_bypass_role() -> None:
    session = _pg_session(dialect="postgresql", execute_results=[_scalar_result(False)])
    with pytest.raises(RuntimeError, match="`rls_bypass` role missing"):
        await verify_rls_binding(session)


async def test_verify_rls_binding_rejects_bypass_role() -> None:
    session = _pg_session(
        dialect="postgresql",
        execute_results=[
            _scalar_result(True),
            _scalar_result(True),
        ],  # role exists; this role bypasses
    )
    with pytest.raises(RuntimeError, match="bypasses row-level security"):
        await verify_rls_binding(session)


async def test_verify_rls_binding_rejects_missing_policies() -> None:
    session = _pg_session(
        dialect="postgresql",
        execute_results=[_scalar_result(True), _scalar_result(False), _all_result([])],
    )
    with pytest.raises(RuntimeError, match="tenant_isolation policies missing"):
        await verify_rls_binding(session)


async def test_verify_rls_binding_passes_when_bound() -> None:
    tables = sorted(_tenant_tables())
    session = _pg_session(
        dialect="postgresql",
        execute_results=[
            _scalar_result(True),  # rls_bypass role provisioned
            _scalar_result(False),  # this role does not bypass
            _all_result([(name,) for name in tables]),
            # every tenant table has RLS ENABLED + FORCED
            _all_result([(name, True, True) for name in tables]),
            # every policy actually tests the app.tenant_id GUC, no extras
            _all_result(
                [
                    (
                        name,
                        "tenant_isolation",
                        "tenant_id::text = NULLIF(current_setting('app.tenant_id', true), '')",
                        "",
                    )
                    for name in tables
                ]
            ),
        ],
    )
    assert await verify_rls_binding(session) is None
    # every tenant-scoped table is checked (from the ORM metadata, no hardcoded list)
    assert {"chunks", "contradictions", "document_versions", "documents", "audit_log"} <= set(
        tables
    )
    # ...and the pg_class/pg_policies statements actually ran (not tautology)
    issued = " ".join(str(call.args[0]) for call in session.execute.await_args_list)
    assert "relforcerowsecurity" in issued
    assert "pg_policies" in issued


def test_require_rls_config_gated_default_off() -> None:
    """Safe backwards-compatible default; opt in with PALIMPSESTO_REQUIRE_RLS."""
    assert Settings(_env_file=None).require_rls is False
    assert Settings(_env_file=None, require_rls=True).require_rls is True


async def test_set_rls_bypass_audits_member_and_refuses_non_member(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Explicit + audited bypass; refuses roles outside `rls_bypass`."""
    ok = _pg_session(dialect="postgresql", execute_results=[_scalar_result(True)])
    with caplog.at_level("WARNING", logger="palimpsesto.audit"):
        await set_rls_bypass(ok, actor="migrator", reason="schema migration")
    assert any("RLS BYPASS" in rec.message and "migrator" in rec.message for rec in caplog.records)

    denied = _pg_session(dialect="postgresql", execute_results=[_scalar_result(False)])
    with pytest.raises(RuntimeError, match="not a member of `rls_bypass`"):
        await set_rls_bypass(denied, actor="app", reason="nope")

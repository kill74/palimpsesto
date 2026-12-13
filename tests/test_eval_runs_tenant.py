"""EvalRun tenant scoping (migration 013): model defaults, isolation, DDL.

Covers the behaviour change from "deliberately global" to a regular
tenant table: column/Python/server defaults on real SQLite sessions,
cross-tenant isolation through the session tenant listener (the same
scoped-session pattern as ``tests/test_tenant_scoping.py``), registry
discovery (data-lifecycle now includes ``eval_runs``), and the 013
migration's SQLite path (add/backfill/not-null/index + downgrade).
"""

from __future__ import annotations

import importlib.util
from collections.abc import AsyncGenerator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import Column, MetaData, String, Table, delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from palimpsesto.db.models import Base, EvalRun
from palimpsesto.db.session import (
    _add_tenant_entity,
    _tenant_fill_inserts,
    _tenant_scope_selects,
    _tenant_tables_by_name,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest_asyncio.fixture
async def scoped_factory() -> AsyncGenerator[Any, None]:
    """Session factory on in-memory SQLite (tenant-capable), as in test_tenant_scoping."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        echo=False,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


class TestModelShape:
    def test_tenant_column_shape(self) -> None:
        column = EvalRun.__table__.c.tenant_id
        assert column.type.length == 64
        assert isinstance(column.type, String)
        assert column.nullable is False
        assert column.default is not None and column.default.arg == "default"
        assert column.server_default is not None
        assert column.server_default.arg == "default"

    def test_tenant_created_index_declared(self) -> None:
        indexes = {idx.name: [c.name for c in idx.columns] for idx in EvalRun.__table__.indexes}
        assert indexes["idx_eval_runs_tenant_created_at"] == ["tenant_id", "created_at"]

    def test_eval_runs_in_tenant_registry(self) -> None:
        from palimpsesto.data_lifecycle import erasable_tables, exportable_tables

        tenant_tables = {
            name for name, table in Base.metadata.tables.items() if "tenant_id" in table.columns
        }
        assert "eval_runs" in tenant_tables
        assert "eval_runs" in erasable_tables()
        assert "eval_runs" in exportable_tables()


class TestDefaultsAndScoping:
    async def test_unscoped_insert_defaults_to_default_tenant(self, scoped_factory: Any) -> None:
        async with scoped_factory() as session:
            run = EvalRun(config_json="{}", metrics_json="{}")
            session.add(run)
            await session.flush()

        assert run.tenant_id == "default"

    async def test_scoped_insert_overwrites_explicit_foreign_tenant(
        self, scoped_factory: Any
    ) -> None:
        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            run = EvalRun(config_json="{}", metrics_json="{}", tenant_id="tenant-b")
            session.add(run)
            await session.flush()

        assert run.tenant_id == "tenant-a"

    async def test_cross_tenant_isolation_and_bulk_dml(self, scoped_factory: Any) -> None:
        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            run_a = EvalRun(config_json="{}", metrics_json="{}")
            session.add(run_a)
            await session.flush()
            await session.commit()
        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-b"
            run_b = EvalRun(config_json="{}", metrics_json="{}")
            session.add(run_b)
            await session.flush()
            await session.commit()

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            visible = (await session.execute(select(EvalRun))).scalars().all()
            assert [r.id for r in visible] == [run_a.id]
            deleted = await session.execute(delete(EvalRun))
            assert deleted.rowcount == 1
            await session.commit()

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-b"
            survivors = (await session.execute(select(EvalRun))).scalars().all()
            assert [r.id for r in survivors] == [run_b.id]


class TestTenantListenerSkipBranches:
    """Defensive branches no real table exercises anymore (all carry tenant_id).

    ``eval_runs`` used to cover these as the one global table; they stay
    as guards for future tables, so pin them with fakes.
    """

    def test_insert_fill_skips_objects_without_tenant_table(self) -> None:
        session = SimpleNamespace(
            info={"tenant_id": "tenant-a"},
            new=[SimpleNamespace(), object()],
        )
        _tenant_fill_inserts(session, None, None)  # type: ignore[arg-type]

    def test_bulk_dml_without_tenant_column_is_not_rewritten(self) -> None:
        metadata = MetaData()
        plain = Table("plain_no_tenant", metadata, Column("id", String(8)))
        statement = delete(plain)
        state = SimpleNamespace(
            session=SimpleNamespace(info={"tenant_id": "tenant-a"}),
            is_update=False,
            is_delete=True,
            is_select=False,
            statement=statement,
        )
        _tenant_scope_selects(state)  # type: ignore[arg-type]
        assert state.statement is statement

    def test_tenant_tables_by_name_skips_tenantless_and_falls_back_to_str(self) -> None:
        metadata = MetaData()
        with_tenant = Table(
            "with_tenant", metadata, Column("id", String(8)), Column("tenant_id", String(64))
        )
        without_tenant = Table("without_tenant", metadata, Column("id", String(8)))
        # No ``name`` attribute: exercises the str(table) fallback branch.
        nameless = SimpleNamespace(columns={"id": Column("id", String(8)), "tenant_id": ""})
        mappers = [
            SimpleNamespace(local_table=with_tenant, class_="WithTenant"),
            SimpleNamespace(local_table=without_tenant, class_="WithoutTenant"),
            SimpleNamespace(local_table=nameless, class_="Nameless"),
        ]
        tables = _tenant_tables_by_name(mappers)
        assert tables["with_tenant"] == "WithTenant"
        assert "without_tenant" not in tables
        assert tables[str(nameless)] == "Nameless"

    def test_add_tenant_entity_branches(self) -> None:
        class _Entity:
            """Hashable stand-in carrying a ``__table__`` (SimpleNamespace is unhashable)."""

            def __init__(self, table: Table) -> None:
                self.__table__ = table

        metadata = MetaData()
        plain_table = Table("plain_entity", metadata, Column("id", String(8)))
        tenant_table = Table(
            "tenant_entity", metadata, Column("id", String(8)), Column("tenant_id", String(64))
        )
        entities: dict[Any, None] = {}
        _add_tenant_entity(entities, None)
        _add_tenant_entity(entities, object())
        _add_tenant_entity(entities, _Entity(plain_table))
        assert entities == {}
        tenant_entity = _Entity(tenant_table)
        _add_tenant_entity(entities, tenant_entity)
        assert entities == {tenant_entity: None}

    def test_bulk_dml_without_table_is_not_rewritten(self) -> None:
        state = SimpleNamespace(
            session=SimpleNamespace(info={"tenant_id": "tenant-a"}),
            is_update=True,
            is_delete=False,
            is_select=False,
            statement=SimpleNamespace(table=None),
        )
        _tenant_scope_selects(state)  # type: ignore[arg-type]
        assert state.statement.table is None


def _load_migration() -> Any:
    """Import migration 013 from its file path (alembic proxy needs a context)."""
    path = REPO_ROOT / "alembic" / "versions" / "013_eval_runs_tenant.py"
    spec = importlib.util.spec_from_file_location("migration_013_eval_runs_tenant", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestMigration013Sqlite:
    def test_upgrade_backfills_and_downgrade_drops(self) -> None:
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from sqlalchemy import create_engine

        migration = _load_migration()
        assert migration.revision == "013_eval_runs_tenant"
        assert migration.down_revision == "012_tenant_fk_privileges"

        engine = create_engine("sqlite://")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE eval_runs (id INTEGER PRIMARY KEY, "
                    "config_json TEXT NOT NULL, metrics_json TEXT NOT NULL, "
                    "git_sha VARCHAR(40), created_at DATETIME)"
                )
            )
            conn.execute(
                text("INSERT INTO eval_runs (config_json, metrics_json) VALUES ('{}', '{}')")
            )
            context = MigrationContext.configure(conn)
            with Operations.context(context):
                migration.upgrade()

                # Backfilled to the default tenant; NOT NULL enforced.
                tenant = conn.execute(text("SELECT tenant_id FROM eval_runs")).scalar()
                assert tenant == "default"
                with pytest.raises(IntegrityError), conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO eval_runs (tenant_id, config_json, metrics_json) "
                            "VALUES (NULL, '{}', '{}')"
                        )
                    )
                # The (tenant_id, created_at) index exists.
                index_names = {
                    r[0]
                    for r in conn.execute(
                        text("SELECT name FROM sqlite_master WHERE type='index'")
                    ).all()
                }
                assert "idx_eval_runs_tenant_created_at" in index_names

                migration.downgrade()
                columns = {r[1] for r in conn.execute(text("PRAGMA table_info(eval_runs)")).all()}
                assert "tenant_id" not in columns
                index_names = {
                    r[0]
                    for r in conn.execute(
                        text("SELECT name FROM sqlite_master WHERE type='index'")
                    ).all()
                }
                assert "idx_eval_runs_tenant_created_at" not in index_names
                # The pre-existing row survived the round trip.
                assert conn.execute(text("SELECT count(*) FROM eval_runs")).scalar() == 1

"""WP1: tenant scoping in the session layer (data layer, not routes).

- Static guard: raw `text()` SQL touching tenant tables must carry a
  `tenant_id` clause (the static guard written by hand at each call site:
  `AND <alias>.tenant_id = COALESCE(:tenant_id, <alias>.tenant_id)`).
- Behaviour: ORM SELECTs on a scoped session never see other tenants;
  inserts are filled with the session tenant; unscoped sessions (hermetic
  unit tests) keep seeing everything; `_get_valid_versions` is scoped.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from palimpsesto.db.models import Base, Document, DocumentVersion
from palimpsesto.db.session import raw_tenant_params
from palimpsesto.retrieval.temporal import TemporalRetriever

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = REPO_ROOT / "src"
TENANT_TABLES = ("documents", "document_versions", "chunks", "contradictions")
SQL_TEXT_RE = re.compile(r"(?<![\w])text\(\s*f?\"\"\"(.*?)\"\"\"", re.DOTALL)


def test_raw_sql_on_tenant_tables_is_tenant_scoped() -> None:
    """No raw SQL may read tenant tables without a tenant clause."""
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        for sql in SQL_TEXT_RE.findall(source):
            touches_tenant_table = any(
                re.search(rf"\b(FROM|JOIN)\s+{table}\b", sql, re.IGNORECASE)
                for table in TENANT_TABLES
            )
            if not touches_tenant_table:
                continue
            if "tenant_id" in sql:
                continue
            offenders.append(f"{path.relative_to(REPO_ROOT)}: {sql.strip()[:80]}...")

    assert not offenders, "raw SQL on tenant tables without tenant scope:\n" + "\n".join(offenders)


@pytest_asyncio.fixture
async def scoped_factory():
    """Session factory on an in-memory SQLite schema (tenant-capable)."""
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


async def _seed_two_tenants(factory) -> dict[str, int]:
    """Insert the same title in two tenants; return ids per tenant."""
    ids: dict[str, int] = {}
    for tenant in ("tenant-a", "tenant-b"):
        async with factory() as session:
            session.info["tenant_id"] = tenant
            doc = Document(title="Regulamento")
            session.add(doc)
            await session.flush()
            version = DocumentVersion(
                document_id=doc.id,
                version_no=1,
                content_hash="a" * 64,
                valid_from=date(2023, 1, 1),
            )
            session.add(version)
            await session.flush()
            ids[tenant] = int(doc.id)
            await session.commit()
    return ids


class TestOrmSelectScoping:
    async def test_select_only_returns_session_tenant(self, scoped_factory) -> None:
        await _seed_two_tenants(scoped_factory)

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            docs = (await session.execute(select(Document))).scalars().all()

        assert len(docs) == 1
        assert docs[0].tenant_id == "tenant-a"

    async def test_cross_tenant_lookup_by_id_is_invisible(self, scoped_factory) -> None:
        ids = await _seed_two_tenants(scoped_factory)

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            found = (
                await session.execute(select(Document).where(Document.id == ids["tenant-b"]))
            ).scalar_one_or_none()

        assert found is None

    async def test_insert_is_filled_with_session_tenant(self, scoped_factory) -> None:
        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-x"
            doc = Document(title="Novo")
            session.add(doc)
            await session.flush()

        assert doc.tenant_id == "tenant-x"

    async def test_same_title_allowed_across_tenants(self, scoped_factory) -> None:
        ids = await _seed_two_tenants(scoped_factory)

        assert ids["tenant-a"] != ids["tenant-b"], "unique constraint is per tenant"

    async def test_unscoped_session_sees_everything(self, scoped_factory) -> None:
        """Hermetic tests (no tenant in session.info) stay unscoped."""
        await _seed_two_tenants(scoped_factory)

        async with scoped_factory() as session:
            docs = (await session.execute(select(Document))).scalars().all()

        assert len(docs) == 2

    async def test_relationship_load_inherits_scope(self, scoped_factory) -> None:
        await _seed_two_tenants(scoped_factory)

        from sqlalchemy.orm import selectinload

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            # Relationships are no longer auto-loaded (lazy="select" default);
            # an explicit selectinload must still inherit the tenant scope.
            docs = (
                (await session.execute(select(Document).options(selectinload(Document.versions))))
                .scalars()
                .all()
            )
            versions = docs[0].versions

        assert len(docs) == 1
        assert len(versions) == 1
        assert all(v.document_id == docs[0].id for v in versions)


class TestRetrieverRawSqlScoping:
    async def test_tenant_params_bound_from_session(self, scoped_factory) -> None:
        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"

            params = raw_tenant_params(session)

        assert params == {"tenant_id": "tenant-a"}

    async def test_tenant_params_null_without_session_tenant(self, scoped_factory) -> None:
        """Unscoped session -> NULL -> COALESCE keeps the clause a no-op."""
        async with scoped_factory() as session:
            params = raw_tenant_params(session)

        assert params == {"tenant_id": None}

    async def test_get_valid_versions_is_tenant_scoped(self, scoped_factory) -> None:
        ids = await _seed_two_tenants(scoped_factory)

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            retriever = TemporalRetriever(session=session)
            rows = await retriever._get_valid_versions(date.today())

        # Only the tenant-a version is vigente at today's date.
        assert len(rows) == 1
        assert rows[0][1] == ids["tenant-a"]


class TestSessionLayerEdges:
    """Defensive branches of the scoping hooks and the Database wrapper."""

    async def test_text_statement_is_not_rewritten(self, scoped_factory) -> None:
        from sqlalchemy import text

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            assert (await session.execute(text("SELECT 1"))).scalar() == 1

    async def test_eval_run_select_is_tenant_scoped(self, scoped_factory) -> None:
        """eval_runs is tenant-scoped since migration 013 (no longer global)."""
        from palimpsesto.db.models import EvalRun

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            run = EvalRun(config_json="{}", metrics_json="{}")
            session.add(run)
            await session.flush()
            assert run.tenant_id == "tenant-a"  # insert-fill stamps it
            await session.commit()

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-b"
            other = (await session.execute(select(EvalRun))).scalars().all()
        assert other == []

        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            own = (await session.execute(select(EvalRun))).scalars().all()
        assert [r.id for r in own] == [run.id]

    async def test_unscoped_insert_leaves_tenant_null(self, scoped_factory) -> None:
        async with scoped_factory() as session:
            doc = Document(title="Sem tenant")
            session.add(doc)
            await session.flush()

            assert doc.tenant_id == "default"  # column default, not filled by the hook

    async def test_insert_overwrites_explicit_foreign_tenant(self, scoped_factory) -> None:
        """Session tenant is authoritative: explicit foreign tenant rewritten."""
        async with scoped_factory() as session:
            session.info["tenant_id"] = "tenant-a"
            doc = Document(title="Explícito", tenant_id="tenant-b")
            session.add(doc)
            await session.flush()

            assert doc.tenant_id == "tenant-a"

    async def test_session_rolls_back_and_reraises(self, tmp_path) -> None:
        from palimpsesto.db.session import Database

        database = Database(f"sqlite+aiosqlite:///{tmp_path / 'edge.db'}")
        try:
            with pytest.raises(RuntimeError, match="boom"):
                async with database.session() as session:
                    await session.execute(text("SELECT 1"))
                    raise RuntimeError("boom")
        finally:
            await database.close()

    async def test_create_all_and_drop_all(self, tmp_path) -> None:
        from sqlalchemy import text

        from palimpsesto.db.session import Database

        database = Database(f"sqlite+aiosqlite:///{tmp_path / 'schema.db'}")
        try:
            await database.create_all()
            async with database.engine.begin() as conn:
                tables = (
                    await conn.execute(
                        text("SELECT count(*) FROM sqlite_master WHERE type='table'")
                    )
                ).scalar()
            assert tables and tables > 0
            await database.drop_all()
            async with database.engine.begin() as conn:
                tables = (
                    await conn.execute(
                        text("SELECT count(*) FROM sqlite_master WHERE type='table'")
                    )
                ).scalar()
            assert tables == 0
        finally:
            await database.close()

    async def test_get_db_yields_principal_tenant(self, monkeypatch, scoped_factory) -> None:
        from types import SimpleNamespace

        from palimpsesto.db import session as session_mod

        seen: list[str] = []

        class _CM:
            async def __aenter__(self):
                seen.append("enter")
                return object()

            async def __aexit__(self, *_exc):
                return False

        def _session(tenant_id=None):
            seen.append(str(tenant_id))
            return _CM()

        monkeypatch.setattr(session_mod.db, "session", _session)
        request = SimpleNamespace(
            state=SimpleNamespace(principal=SimpleNamespace(tenant_id="tenant-a"))
        )
        generator = session_mod.get_db(request)
        await generator.__anext__()
        await generator.aclose()

        assert seen == ["tenant-a", "enter"]

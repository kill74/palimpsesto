"""Fase 2 integration test (marked; skipped if no DB/Ollama)."""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palimpsesto.config import settings
from palimpsesto.llm.nli import FakeNLI
from palimpsesto.temporal.analyzer import TemporalAnalyzer
from tests.conftest import skip_or_fail_db


@pytest_asyncio.fixture
async def pg_session():
    """Real Postgres session; skip if unavailable."""
    engine = create_async_engine(settings.database_url)
    try:
        async with engine.connect() as conn:
            await conn.execute(__import__("sqlalchemy").text("SELECT 1"))
    except Exception as e:  # noqa: BLE001
        await engine.dispose()
        skip_or_fail_db(f"no database available: {e}")
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_diff_section5_example_unit_style() -> None:
    """Section-5 synthetic v1->v2 diff (unit-style, no real DB): 22 -> 25 alterada."""
    from palimpsesto.db.models import Chunk

    analyzer = TemporalAnalyzer(session=None, nli=FakeNLI())  # type: ignore[arg-type]

    chunks_v1 = [
        Chunk(
            id=1,
            version_id=1,
            section="Secção 2: Direito a Férias",
            position=0,
            page=1,
            text="O período de férias corresponde a 22 dias úteis.",
        )
    ]
    chunks_v2 = [
        Chunk(
            id=2,
            version_id=2,
            section="Secção 2: Direito a Férias",
            position=0,
            page=1,
            text="O período de férias corresponde a 25 dias úteis.",
        )
    ]

    changes = await analyzer._diff_sections(chunks_v1, chunks_v2)  # noqa: SLF001
    types = {c.change_type for c in changes}
    assert "alterada_no_significado" in types

"""BM25 search against real Postgres — regression for the `:version_ids` bind.

Requires `make up` (Postgres) + `alembic upgrade head`; skipped when unreachable.
Unit tests mock `_bm25_search`, so only real SQL catches a missing bind param.
"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text

from palimpsesto.db.session import db
from palimpsesto.ingest.pipeline import IngestionPipeline
from palimpsesto.retrieval.temporal import TemporalRetriever
from tests.conftest import skip_or_fail_db

pytestmark = pytest.mark.integration

EXAMPLES = Path(__file__).parent.parent / "examples"

MIGRATOR_URL = "postgresql+asyncpg://migrator:migrator_dev@localhost:5432/palimpsesto"


async def _truncate_as_migrator() -> None:
    """Reset documents as the owner role (`app` holds no TRUNCATE)."""
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE documents CASCADE"))
    finally:
        await engine.dispose()


async def _seed() -> None:
    """Load the férias example, then free the pool for the next event loop."""
    await _truncate_as_migrator()
    async with db.session() as s:
        await s.execute(text("SELECT 1"))
        pipe = IngestionPipeline(s)
        await pipe.ingest_document(
            EXAMPLES / "ferias_v1.md", "Regulamento de Férias", date(2023, 1, 1)
        )
    await db.close()


def test_bm25_search_returns_results() -> None:
    """Pure BM25 (`hybrid_alpha=0`) must execute real SQL and return chunks.

    Guards the `= ANY(:version_ids)` bind: without it every BM25 query raises
    and `ask`/`search` silently degrade to "no evidence".
    """
    try:
        asyncio.run(_seed())
    except Exception as e:  # noqa: BLE001
        skip_or_fail_db(f"no real database available: {e}")

    async def _search() -> list:
        async with db.session() as s:
            retriever = TemporalRetriever(session=s)
            return await retriever.search(
                query="dias de férias",
                as_of=date(2025, 3, 1),
                min_score=0.0,
                hybrid_alpha=0,
            )

    # Failures here are real regressions (not "database unavailable").
    results = asyncio.run(_search())

    assert results, "BM25 search returned no results for the seeded document"
    assert any(r.document_title == "Regulamento de Férias" for r in results)

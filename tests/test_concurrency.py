"""Concurrency regression: parallel ingests of one document stay consistent."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from palimpsesto.db.session import db
from palimpsesto.ingest.pipeline import IngestionPipeline, VersionConflictError
from tests.conftest import skip_or_fail_db

pytestmark = pytest.mark.integration

MIGRATOR_URL = "postgresql+asyncpg://migrator:migrator_dev@localhost:5432/palimpsesto"


@pytest.fixture
async def pg() -> bool:
    try:
        async with db.engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        skip_or_fail_db("no real database available")
    return True


async def test_concurrent_ingest_is_consistent_and_retryable(pg: bool, tmp_path: Path) -> None:
    """Losers get a retryable VersionConflictError (never a generic IngestionError)."""
    # Cleanup as migrator (owner): `app` no longer holds TRUNCATE
    # (least-privilege grants, migration 012) -- by design.
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE documents CASCADE"))
    finally:
        await engine.dispose()

    paths = []
    for i in range(6):
        path = tmp_path / f"doc_{i}.md"
        path.write_text(f"# Stress\n\nConteúdo único {i}.\n" * 5, encoding="utf-8")
        paths.append(path)

    async def one(i: int) -> str:
        try:
            async with db.session(tenant_id="stress") as session:
                pipeline = IngestionPipeline(session)

                async def _no_embedding(_text: str) -> None:
                    return None

                pipeline._embed_chunk = _no_embedding  # type: ignore[method-assign]
                await pipeline.ingest_document(paths[i], "Stress Doc", date(2024, 1, 1 + i))
                await session.commit()
                return "ok"
        except VersionConflictError:
            return "conflict"

    outcomes = await asyncio.gather(*(one(i) for i in range(6)))
    assert set(outcomes) <= {"ok", "conflict"}, outcomes
    assert "ok" in outcomes
    async with db.session(tenant_id="stress") as session:
        current = (
            await session.execute(
                text("SELECT count(*) FROM document_versions WHERE known_to IS NULL")
            )
        ).scalar()
        overlap = (
            await session.execute(
                text(
                    "SELECT count(*) FROM document_versions a JOIN document_versions b "
                    "ON a.id < b.id AND a.document_id = b.document_id "
                    "AND a.known_to IS NULL AND b.known_to IS NULL "
                    "AND daterange(a.valid_from, a.valid_to, '[)') && daterange(b.valid_from, b.valid_to, '[)')"
                )
            )
        ).scalar()
    assert current == 1  # exactly one current belief per document
    assert overlap == 0

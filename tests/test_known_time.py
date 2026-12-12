"""Bitemporal knowledge-time tests (ADR 0002). Integration: real Postgres.

RLS and the current-belief exclusion constraint only exist on PostgreSQL, so
these are `integration` tests, skipped when no database is reachable. Run as
the non-superuser `app` role like the other RLS tests.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from palimpsesto.db.models import Document, DocumentVersion, VersionStatus
from palimpsesto.db.session import db
from palimpsesto.ingest.pipeline import IngestionPipeline
from palimpsesto.retrieval.temporal import TemporalRetriever
from tests.conftest import skip_or_fail_db

pytestmark = pytest.mark.integration
EXAMPLES = Path(__file__).parent.parent / "examples"
MIGRATOR_URL = "postgresql+asyncpg://migrator:migrator_dev@localhost:5432/palimpsesto"


@pytest.fixture
async def pg() -> bool:
    """Skip when Postgres is unreachable (same contract as test_rls_integration)."""
    try:
        async with db.engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        skip_or_fail_db("no real database available")
    return True


async def _truncate() -> None:
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE documents CASCADE"))
    finally:
        await engine.dispose()


async def _ingest_versions(tenant: str, names: list[tuple[str, date]]) -> list[int]:
    """Ingest versions through the real pipeline, one transaction each.

    Separate transactions matter: Postgres `now()` is transaction-start time,
    so `known_from` would be identical for versions ingested together.
    """
    ids: list[int] = []
    for name, valid_from in names:
        async with db.session(tenant_id=tenant) as session:
            pipeline = IngestionPipeline(session)

            async def _no_embedding(_text: str) -> None:
                return None

            pipeline._embed_chunk = _no_embedding  # type: ignore[method-assign]
            version = await pipeline.ingest_document(
                EXAMPLES / name, "Regulamento de Férias", valid_from
            )
            ids.append(version.id)
            await session.commit()
    return ids


async def _versions() -> list[DocumentVersion]:
    async with db.session(tenant_id="known-test") as session:
        return list(
            (await session.execute(select(DocumentVersion).order_by(DocumentVersion.version_no)))
            .scalars()
            .all()
        )


async def test_write_path_closes_knowledge_time(pg: bool) -> None:
    """Superseding sets known_to on the old belief; the new one stays current."""
    await _truncate()
    ids = await _ingest_versions(
        "known-test",
        [
            ("ferias_v1.md", date(2023, 1, 1)),
            ("ferias_v2.md", date(2024, 9, 1)),
            ("ferias_v3.md", date(2025, 9, 1)),
        ],
    )
    rows = await _versions()
    assert [r.id for r in rows] == ids
    assert rows[0].known_to is not None and rows[1].known_to is not None
    assert rows[2].known_to is None  # current belief
    assert rows[0].valid_to == rows[1].valid_from
    assert all(r.known_from is not None for r in rows)


async def test_backward_compat_and_past_known_time(pg: bool) -> None:
    """known_at=now reproduces as_of; a past known_at excludes later information."""
    await _truncate()
    await _ingest_versions(
        "known-test", [("ferias_v1.md", date(2023, 1, 1)), ("ferias_v2.md", date(2024, 9, 1))]
    )
    rows = await _versions()
    # strictly inside v1's knowledge interval (after it was learned, before closed)
    t_between = rows[0].known_from + (rows[0].known_to - rows[0].known_from) / 2
    async with db.session(tenant_id="known-test") as session:
        retriever = TemporalRetriever(session=session)
        now_ids = [r[0] for r in await retriever._get_valid_versions(date(2026, 1, 1))]
        past_ids = [r[0] for r in await retriever._get_valid_versions(date(2026, 1, 1), t_between)]
    assert now_ids == [rows[1].id]  # backward compatible with as_of
    assert past_ids == [rows[0].id]  # no information from the future


async def test_past_known_at_stable_after_later_write(pg: bool) -> None:
    """Invariant (c): a later write does not change a past belief."""
    await _truncate()
    await _ingest_versions(
        "known-test", [("ferias_v1.md", date(2023, 1, 1)), ("ferias_v2.md", date(2024, 9, 1))]
    )
    rows = await _versions()
    t_between = rows[0].known_from + (rows[0].known_to - rows[0].known_from) / 2
    async with db.session(tenant_id="known-test") as session:
        retriever = TemporalRetriever(session=session)
        before = [r[0] for r in await retriever._get_valid_versions(date(2026, 1, 1), t_between)]
    await _ingest_versions("known-test", [("manual_colaborador_v4.md", date(2026, 1, 1))])
    async with db.session(tenant_id="known-test") as session:
        retriever = TemporalRetriever(session=session)
        after = [r[0] for r in await retriever._get_valid_versions(date(2026, 1, 1), t_between)]
    assert after == before


async def test_current_belief_exclusion_constraint(pg: bool) -> None:
    """Two current-belief rows with overlapping valid ranges are rejected."""
    await _truncate()
    async with db.session(tenant_id="known-test") as session:
        doc = Document(title="Overlap", source_uri=None)
        session.add(doc)
        await session.flush()
        session.add(
            DocumentVersion(
                document_id=doc.id,
                version_no=1,
                content_hash="a" * 64,
                valid_from=date(2020, 1, 1),
                status=VersionStatus.VIGENTE,
            )
        )
        session.add(
            DocumentVersion(
                document_id=doc.id,
                version_no=2,
                content_hash="b" * 64,
                valid_from=date(2021, 1, 1),
                status=VersionStatus.VIGENTE,
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()


async def test_known_time_two_tenant_isolation(pg: bool) -> None:
    """Knowledge-time queries are tenant-scoped (RLS layer)."""
    await _truncate()
    await _ingest_versions("known-test", [("ferias_v1.md", date(2023, 1, 1))])
    await _ingest_versions("known-other", [("ferias_v1.md", date(2023, 1, 1))])
    async with db.session(tenant_id="known-test") as session:
        retriever = TemporalRetriever(session=session)
        rows = await retriever._get_valid_versions(date(2026, 1, 1))
        assert rows
        # raw SQL bypasses the ORM filter; RLS must still hide the other tenant
        others = (
            await session.execute(
                text("SELECT count(*) FROM document_versions WHERE tenant_id = 'known-other'")
            )
        ).scalar()
        assert others == 0

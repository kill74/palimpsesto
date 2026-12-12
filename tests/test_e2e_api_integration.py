"""End-to-end integration: ingest férias v1->v3, GET /diff via API (real DB + Ollama).

Requires `make up`. Skipped if Postgres unreachable. `@pytest.mark.integration`.
"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from palimpsesto.api.main import app
from palimpsesto.db.session import db
from palimpsesto.ingest.pipeline import IngestionPipeline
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


async def _setup() -> int:
    await _truncate_as_migrator()
    async with db.session() as s:
        await s.execute(text("SELECT 1"))
        pipe = IngestionPipeline(s)
        await pipe.ingest_document(
            EXAMPLES / "ferias_v1.md", "Regulamento de Férias", date(2023, 1, 1), date(2024, 8, 31)
        )
        await pipe.ingest_document(
            EXAMPLES / "ferias_v2.md", "Regulamento de Férias", date(2024, 9, 1), date(2025, 8, 31)
        )
        await pipe.ingest_document(
            EXAMPLES / "ferias_v3.md", "Regulamento de Férias", date(2025, 9, 1)
        )
        doc_id = (
            await s.execute(text("SELECT id FROM documents WHERE title='Regulamento de Férias'"))
        ).scalar_one()
    await db.close()
    return int(doc_id)


def test_e2e_ferias_v1_v3_diff_via_api() -> None:
    try:
        doc_id = asyncio.run(_setup())
    except Exception as e:  # noqa: BLE001
        skip_or_fail_db(f"no real database available: {e}")

    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.get("/diff", params={"doc": doc_id, "from_version": 1, "to_version": 3})
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["version_a"]["version_no"] == 1
        assert data["version_b"]["version_no"] == 3
        assert data["alignment_mode"] in ("semantic", "positional")

        content_changes = [c for c in data["changes"] if not c.get("is_metadata")]
        types = {c["change_type"] for c in content_changes}
        assert "alterada_no_significado" in types, types
        assert all(not (c.get("section_a") or "").startswith("Versão") for c in content_changes)

        for c in content_changes:
            for key in (
                "similarity",
                "nli_ab",
                "nli_ba",
                "nli_score",
                "nli_available",
                "nli_status",
                "summary",
            ):
                assert key in c
            if c["nli_status"] == "unavailable":
                assert c["nli_available"] is False

    # cleanup (as migrator: `app` holds no TRUNCATE by design)
    asyncio.run(_truncate_as_migrator())

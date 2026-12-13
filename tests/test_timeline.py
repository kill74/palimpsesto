"""Document timeline endpoint (`GET /documents/{id}/timeline`).

Real-SQLite ``session`` + direct route-function calls: ordering by
``version_no``, verbatim valid/knowledge intervals, supersedes link,
empty-timeline shape, and the existence-checked 404. RBAC registry
coverage for the new route is auto-asserted by ``tests/test_rbac.py``;
one direct registry assertion lives here too.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.auth import Role
from palimpsesto.api.rbac import required_role
from palimpsesto.api.routes.timeline import get_document_timeline
from palimpsesto.db.models import Document, DocumentVersion, VersionStatus

JAN = datetime(2024, 1, 1, tzinfo=UTC)
JUN = datetime(2024, 6, 1, tzinfo=UTC)


async def _seed_timeline_doc(
    session: AsyncSession,
) -> tuple[Document, DocumentVersion, DocumentVersion]:
    """Document whose versions are *inserted* out of version_no order.

    Explicit ids are reversed against version numbers (v2 gets the
    smaller rowid and is flushed first), so an unordered scan would
    return v2 before v1 -- only a real ``ORDER BY version_no`` passes.
    """
    doc = Document(title="Timeline Doc")
    session.add(doc)
    await session.flush()
    v1 = DocumentVersion(
        id=202,
        document_id=doc.id,
        version_no=1,
        content_hash="a" * 64,
        valid_from=date(2024, 1, 1),
        valid_to=date(2024, 6, 1),
        known_from=JAN,
        known_to=JUN,
        status=VersionStatus.SUBSTITUIDA,
    )
    v2 = DocumentVersion(
        id=201,
        document_id=doc.id,
        version_no=2,
        content_hash="b" * 64,
        valid_from=date(2024, 6, 1),
        valid_to=None,
        known_from=JUN,
        known_to=None,
        supersedes_id=v1.id,
        status=VersionStatus.VIGENTE,
    )
    session.add(v2)
    await session.flush()
    session.add(v1)
    await session.flush()
    return doc, v1, v2


def test_timeline_route_registered_as_reader() -> None:
    assert required_role("GET", "/documents/{document_id}/timeline") == Role.READER


async def test_timeline_orders_by_version_no_and_returns_fields(
    session: AsyncSession,
) -> None:
    doc, v1, v2 = await _seed_timeline_doc(session)
    response = await get_document_timeline(document_id=doc.id, db=session)

    assert response.document_id == doc.id
    assert response.title == "Timeline Doc"
    assert [v.version_no for v in response.versions] == [1, 2]

    first, second = response.versions
    assert first.version_id == v1.id
    assert first.status == "substituida"
    assert first.valid_from == date(2024, 1, 1)
    assert first.valid_to == date(2024, 6, 1)
    assert first.known_from.replace(tzinfo=UTC) == JAN
    assert first.known_to.replace(tzinfo=UTC) == JUN
    assert first.supersedes_id is None
    assert first.content_hash == "a" * 64

    assert second.version_id == v2.id
    assert second.status == "vigente"
    assert second.valid_from == date(2024, 6, 1)
    assert second.valid_to is None
    assert second.known_from.replace(tzinfo=UTC) == JUN
    assert second.known_to is None
    assert second.supersedes_id == v1.id
    assert second.content_hash == "b" * 64


async def test_timeline_missing_document_is_404(session: AsyncSession) -> None:
    with pytest.raises(HTTPException) as exc:
        await get_document_timeline(document_id=999999, db=session)
    assert exc.value.status_code == 404
    assert exc.value.detail == "Document not found"


async def test_timeline_document_without_versions_is_empty(session: AsyncSession) -> None:
    doc = Document(title="Empty Timeline Doc")
    session.add(doc)
    await session.flush()

    response = await get_document_timeline(document_id=doc.id, db=session)
    assert response.document_id == doc.id
    assert response.title == "Empty Timeline Doc"
    assert response.versions == []

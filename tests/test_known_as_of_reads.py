"""`known_as_of` on temporal reads: diff, contradictions list, supersedes.

Real-SQLite ``session`` + direct route-function calls discriminate the
belief-interval branches (believed / not-yet / already-closed, detection
time boundaries); TestClient covers the HTTP 422 surface. Semantics per
``docs/adr/0003-known-as-of-reads.md``: omitted = legacy, supplied =
belief-scoped.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.main import app
from palimpsesto.api.routes.contradictions import list_contradictions
from palimpsesto.api.routes.diff import diff, diff_post
from palimpsesto.api.routes.supersedes import (
    _believed_at,
    _filter_candidates_by_known_at,
    get_supersedes_suggestions,
)
from palimpsesto.api.schemas import DiffRequest
from palimpsesto.db.models import Chunk, Contradiction, Document, DocumentVersion, VersionStatus

JAN = datetime(2024, 1, 1, tzinfo=UTC)
MAY = datetime(2024, 5, 1, tzinfo=UTC)
JUN = datetime(2024, 6, 1, tzinfo=UTC)
JUL = datetime(2024, 7, 1, tzinfo=UTC)
DEC31 = datetime(2024, 12, 31, tzinfo=UTC)
FUTURE = datetime.now(UTC) + timedelta(days=1)
NAIVE = datetime(2024, 1, 1)  # noqa: DTZ001 - deliberately naive


async def _seed_diff_doc(
    session: AsyncSession,
) -> tuple[int, DocumentVersion, DocumentVersion]:
    """Document with v1 believed [Jan, Dec31) and v2 believed [Jun, open)."""
    doc = Document(title="Known-as-of diff doc")
    session.add(doc)
    await session.flush()
    v1 = DocumentVersion(
        document_id=doc.id,
        version_no=1,
        content_hash="a" * 64,
        valid_from=date(2024, 1, 1),
        valid_to=date(2024, 12, 31),
        known_from=JAN,
        known_to=DEC31,
        status=VersionStatus.VIGENTE,
    )
    v2 = DocumentVersion(
        document_id=doc.id,
        version_no=2,
        content_hash="b" * 64,
        valid_from=date(2024, 6, 1),
        valid_to=None,
        known_from=JUN,
        known_to=None,
        status=VersionStatus.VIGENTE,
    )
    session.add_all([v1, v2])
    await session.flush()
    return doc.id, v1, v2


# ---------------------------------------------------------------------------
# diff (GET handler, direct calls)
# ---------------------------------------------------------------------------


async def test_diff_legacy_none_ignores_belief_intervals(session: AsyncSession) -> None:
    doc_id, v1, v2 = await _seed_diff_doc(session)
    response = await diff(doc=doc_id, from_version=1, to_version=2, known_as_of=None, db=session)
    assert response.version_a.id == v1.id
    assert response.version_b.id == v2.id


async def test_diff_both_believed_at_t_succeeds(session: AsyncSession) -> None:
    doc_id, v1, v2 = await _seed_diff_doc(session)
    response = await diff(doc=doc_id, from_version=1, to_version=2, known_as_of=JUL, db=session)
    assert response.version_a.id == v1.id
    assert response.version_b.id == v2.id


async def test_diff_at_v2_known_from_boundary_succeeds(session: AsyncSession) -> None:
    # Inclusive lower bound: known_from <= T (T exactly == v2.known_from).
    doc_id, _v1, v2 = await _seed_diff_doc(session)
    response = await diff(doc=doc_id, from_version=1, to_version=2, known_as_of=JUN, db=session)
    assert response.version_b.id == v2.id


async def test_diff_before_v2_known_from_is_404(session: AsyncSession) -> None:
    doc_id, _v1, _v2 = await _seed_diff_doc(session)
    with pytest.raises(HTTPException) as exc:
        await diff(doc=doc_id, from_version=1, to_version=2, known_as_of=MAY, db=session)
    assert exc.value.status_code == 404
    assert exc.value.detail == "Version not found"


async def test_diff_at_v1_known_to_boundary_is_404(session: AsyncSession) -> None:
    # Exclusive upper bound: T < known_to (T exactly == v1.known_to is out).
    doc_id, _v1, _v2 = await _seed_diff_doc(session)
    with pytest.raises(HTTPException) as exc:
        await diff(doc=doc_id, from_version=1, to_version=2, known_as_of=DEC31, db=session)
    assert exc.value.status_code == 404


async def test_diff_naive_known_as_of_is_422(session: AsyncSession) -> None:
    doc_id, _v1, _v2 = await _seed_diff_doc(session)
    with pytest.raises(HTTPException) as exc:
        await diff(doc=doc_id, from_version=1, to_version=2, known_as_of=NAIVE, db=session)
    assert exc.value.status_code == 422
    assert exc.value.detail == "known_as_of must be timezone-aware (UTC)"


async def test_diff_future_known_as_of_is_422(session: AsyncSession) -> None:
    doc_id, _v1, _v2 = await _seed_diff_doc(session)
    with pytest.raises(HTTPException) as exc:
        await diff(doc=doc_id, from_version=1, to_version=2, known_as_of=FUTURE, db=session)
    assert exc.value.status_code == 422
    assert exc.value.detail == "known_as_of must not be in the future"


# ---------------------------------------------------------------------------
# diff (POST schema + delegation)
# ---------------------------------------------------------------------------


def test_diff_request_defaults_known_as_of_none() -> None:
    request = DiffRequest(document_id=1, from_version=1, to_version=2)
    assert request.known_as_of is None


def test_diff_request_accepts_valid_known_as_of() -> None:
    request = DiffRequest(document_id=1, from_version=1, to_version=2, known_as_of=JUL)
    assert request.known_as_of == JUL


def test_diff_request_rejects_naive_known_as_of() -> None:
    with pytest.raises(ValidationError) as exc:
        DiffRequest(document_id=1, from_version=1, to_version=2, known_as_of=NAIVE)
    assert "known_as_of must be timezone-aware (UTC)" in str(exc.value)


def test_diff_request_rejects_future_known_as_of() -> None:
    with pytest.raises(ValidationError) as exc:
        DiffRequest(document_id=1, from_version=1, to_version=2, known_as_of=FUTURE)
    assert "known_as_of must not be in the future" in str(exc.value)


async def test_diff_post_delegates_belief_scope(session: AsyncSession) -> None:
    doc_id, v1, v2 = await _seed_diff_doc(session)
    ok = await diff_post(
        request=DiffRequest(document_id=doc_id, from_version=1, to_version=2, known_as_of=JUL),
        db=session,
    )
    assert ok.version_a.id == v1.id
    assert ok.version_b.id == v2.id

    with pytest.raises(HTTPException) as exc:
        await diff_post(
            request=DiffRequest(document_id=doc_id, from_version=1, to_version=2, known_as_of=MAY),
            db=session,
        )
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# contradictions list
# ---------------------------------------------------------------------------


async def _seed_contradictions(session: AsyncSession) -> tuple[int, int]:
    doc = Document(title="Known-as-of contradictions doc")
    session.add(doc)
    await session.flush()
    version = DocumentVersion(
        document_id=doc.id,
        version_no=1,
        content_hash="c" * 64,
        valid_from=date(2024, 1, 1),
        known_from=JAN,
        known_to=None,
        status=VersionStatus.VIGENTE,
    )
    session.add(version)
    await session.flush()
    chunks = [
        Chunk(version_id=version.id, position=pos, text=f"chunk text {pos}") for pos in range(3)
    ]
    session.add_all(chunks)
    await session.flush()
    jan15 = datetime(2024, 1, 15, tzinfo=UTC)
    jun15 = datetime(2024, 6, 15, tzinfo=UTC)
    early = Contradiction(
        chunk_a_id=chunks[0].id,
        chunk_b_id=chunks[1].id,
        nli_score=0.9,
        created_at=jan15,
        updated_at=jan15,
    )
    late = Contradiction(
        chunk_a_id=chunks[0].id,
        chunk_b_id=chunks[2].id,
        nli_score=0.8,
        created_at=jun15,
        updated_at=jun15,
    )
    session.add_all([early, late])
    await session.flush()
    return early.id, late.id


async def test_contradictions_legacy_none_unfiltered(session: AsyncSession) -> None:
    early_id, late_id = await _seed_contradictions(session)
    response = await list_contradictions(
        status=None, as_of=None, known_as_of=None, skip=0, limit=100, db=session
    )
    assert response.total == 2
    assert {c.id for c in response.contradictions} == {early_id, late_id}


async def test_contradictions_known_as_of_keeps_only_detected_by_t(
    session: AsyncSession,
) -> None:
    early_id, _late_id = await _seed_contradictions(session)
    response = await list_contradictions(
        status=None, as_of=None, known_as_of=MAY, skip=0, limit=100, db=session
    )
    assert response.total == 1
    assert [c.id for c in response.contradictions] == [early_id]


async def test_contradictions_known_as_of_at_detection_instant_includes_row(
    session: AsyncSession,
) -> None:
    # Inclusive: created_at <= T (T exactly == late.created_at).
    _early_id, late_id = await _seed_contradictions(session)
    jun15 = datetime(2024, 6, 15, tzinfo=UTC)
    response = await list_contradictions(
        status=None, as_of=None, known_as_of=jun15, skip=0, limit=100, db=session
    )
    assert response.total == 2
    assert late_id in {c.id for c in response.contradictions}


async def test_contradictions_known_as_of_before_all_is_empty(session: AsyncSession) -> None:
    await _seed_contradictions(session)
    response = await list_contradictions(
        status=None, as_of=None, known_as_of=JAN, skip=0, limit=100, db=session
    )
    assert response.total == 0
    assert response.contradictions == []


async def test_contradictions_naive_known_as_of_is_422(session: AsyncSession) -> None:
    with pytest.raises(HTTPException) as exc:
        await list_contradictions(
            status=None, as_of=None, known_as_of=NAIVE, skip=0, limit=100, db=session
        )
    assert exc.value.status_code == 422
    assert exc.value.detail == "known_as_of must be timezone-aware (UTC)"


async def test_contradictions_future_known_as_of_is_422(session: AsyncSession) -> None:
    with pytest.raises(HTTPException) as exc:
        await list_contradictions(
            status=None, as_of=None, known_as_of=FUTURE, skip=0, limit=100, db=session
        )
    assert exc.value.status_code == 422
    assert exc.value.detail == "known_as_of must not be in the future"


# ---------------------------------------------------------------------------
# supersedes: pure helpers
# ---------------------------------------------------------------------------


def _version(version_id: int, known_from: datetime, known_to: datetime | None) -> DocumentVersion:
    return DocumentVersion(
        id=version_id,
        document_id=1,
        version_no=version_id,
        content_hash=f"{version_id:064d}",
        valid_from=date(2024, 1, 1),
        known_from=known_from,
        known_to=known_to,
    )


def _candidate(older_id: int, newer_id: int) -> dict[str, Any]:
    return {
        "supersedes_id": older_id,
        "superseded_by_id": newer_id,
        "similarity": 0.9,
        "older_version_no": older_id,
        "newer_version_no": newer_id,
        "older_valid_from": date(2024, 1, 1),
        "newer_valid_from": date(2024, 6, 1),
    }


def test_believed_at_boundaries() -> None:
    version = _version(1, JAN, DEC31)
    assert _believed_at(version, JAN) is True  # inclusive lower
    assert _believed_at(version, JUL) is True
    assert _believed_at(version, DEC31) is False  # exclusive upper
    assert _believed_at(version, datetime(2023, 12, 31, tzinfo=UTC)) is False
    open_version = _version(2, JUN, None)
    assert _believed_at(open_version, JUL) is True  # open upper bound
    assert _believed_at(open_version, MAY) is False


def test_believed_at_treats_naive_bounds_as_utc() -> None:
    # SQLite reads TIMESTAMPTZ columns back naive; the predicate must
    # interpret them as UTC instead of raising TypeError.
    naive_version = _version(
        3,
        datetime(2024, 1, 1),  # noqa: DTZ001 - deliberately naive bounds
        datetime(2024, 12, 31),  # noqa: DTZ001
    )
    assert _believed_at(naive_version, JUL) is True
    assert _believed_at(naive_version, datetime(2025, 1, 1, tzinfo=UTC)) is False


def test_filter_candidates_requires_both_believed() -> None:
    older = _version(1, JAN, DEC31)
    newer = _version(2, JUN, None)
    by_id = {1: older, 2: newer}
    kept = _candidate(1, 2)
    assert _filter_candidates_by_known_at([kept], by_id, JUL) == [kept]
    # Newer not yet believed at MAY.
    assert _filter_candidates_by_known_at([kept], by_id, MAY) == []
    # Older no longer believed at DEC31 (exclusive upper bound).
    assert _filter_candidates_by_known_at([kept], by_id, DEC31) == []


def test_filter_candidates_drops_missing_rows() -> None:
    older = _version(1, JAN, None)
    candidate = _candidate(1, 2)
    # Newer row missing from the loaded map.
    assert _filter_candidates_by_known_at([candidate], {1: older}, JUL) == []
    # Older row missing from the loaded map.
    newer = _version(2, JAN, None)
    assert _filter_candidates_by_known_at([candidate], {2: newer}, JUL) == []


def test_filter_candidates_drops_when_only_newer_believed() -> None:
    closed_older = _version(1, JAN, JUN)  # not believed at JUL
    open_newer = _version(2, JAN, None)
    candidate = _candidate(1, 2)
    assert _filter_candidates_by_known_at([candidate], {1: closed_older, 2: open_newer}, JUL) == []


def test_filter_candidates_drops_when_only_older_believed() -> None:
    open_older = _version(1, JAN, None)
    future_newer = _version(2, datetime(2024, 9, 1, tzinfo=UTC), None)  # not yet at JUL
    candidate = _candidate(1, 2)
    assert _filter_candidates_by_known_at([candidate], {1: open_older, 2: future_newer}, JUL) == []


# ---------------------------------------------------------------------------
# supersedes: route integration (real analyzer + chunks)
# ---------------------------------------------------------------------------


async def _seed_supersedes_doc(session: AsyncSession) -> tuple[int, int, int]:
    doc = Document(title="Known-as-of supersedes doc")
    session.add(doc)
    await session.flush()
    older = DocumentVersion(
        document_id=doc.id,
        version_no=1,
        content_hash="d" * 64,
        valid_from=date(2024, 1, 1),
        known_from=JAN,
        known_to=JUL,
        status=VersionStatus.SUBSTITUIDA,
    )
    newer = DocumentVersion(
        document_id=doc.id,
        version_no=2,
        content_hash="e" * 64,
        valid_from=date(2024, 6, 1),
        known_from=JUN,
        known_to=None,
        status=VersionStatus.VIGENTE,
    )
    session.add_all([older, newer])
    await session.flush()
    text = "alpha beta gamma delta epsilon zeta"
    session.add_all(
        [
            Chunk(version_id=older.id, position=0, text=text),
            Chunk(version_id=newer.id, position=0, text=text),
        ]
    )
    await session.flush()
    return doc.id, older.id, newer.id


async def test_supersedes_legacy_none_returns_candidate(session: AsyncSession) -> None:
    doc_id, older_id, newer_id = await _seed_supersedes_doc(session)
    response = await get_supersedes_suggestions(
        document_id=doc_id, min_similarity=0.5, known_as_of=None, db=session
    )
    assert response.total == 1
    assert response.candidates[0].supersedes_id == older_id
    assert response.candidates[0].superseded_by_id == newer_id


async def test_supersedes_both_believed_at_t_kept(session: AsyncSession) -> None:
    # Overlap window: older believed until JUL (exclusive), newer from JUN.
    doc_id, older_id, _newer_id = await _seed_supersedes_doc(session)
    overlap = datetime(2024, 6, 15, tzinfo=UTC)
    response = await get_supersedes_suggestions(
        document_id=doc_id, min_similarity=0.5, known_as_of=overlap, db=session
    )
    assert response.total == 1
    assert response.candidates[0].supersedes_id == older_id


async def test_supersedes_newer_not_yet_believed_dropped(session: AsyncSession) -> None:
    doc_id, _older_id, _newer_id = await _seed_supersedes_doc(session)
    response = await get_supersedes_suggestions(
        document_id=doc_id, min_similarity=0.5, known_as_of=MAY, db=session
    )
    assert response.total == 0


async def test_supersedes_older_no_longer_believed_dropped(session: AsyncSession) -> None:
    doc_id, _older_id, _newer_id = await _seed_supersedes_doc(session)
    after_close = datetime(2024, 8, 1, tzinfo=UTC)
    response = await get_supersedes_suggestions(
        document_id=doc_id, min_similarity=0.5, known_as_of=after_close, db=session
    )
    assert response.total == 0


async def test_supersedes_no_candidates_with_known_as_of_still_empty(
    session: AsyncSession,
) -> None:
    # known_as_of supplied but detection finds nothing (single version =>
    # no pairs): the post-filter's candidate-id load must be skipped and
    # the empty result returned unchanged.
    doc = Document(title="Known-as-of supersedes single-version doc")
    session.add(doc)
    await session.flush()
    only = DocumentVersion(
        document_id=doc.id,
        version_no=1,
        content_hash="f" * 64,
        valid_from=date(2024, 1, 1),
        known_from=JAN,
        known_to=None,
        status=VersionStatus.VIGENTE,
    )
    session.add(only)
    await session.flush()
    session.add(Chunk(version_id=only.id, position=0, text="alpha beta gamma"))
    await session.flush()

    response = await get_supersedes_suggestions(
        document_id=doc.id, min_similarity=0.5, known_as_of=JUL, db=session
    )
    assert response.total == 0
    assert response.candidates == []


async def test_supersedes_naive_known_as_of_is_422(session: AsyncSession) -> None:
    with pytest.raises(HTTPException) as exc:
        await get_supersedes_suggestions(
            document_id=1, min_similarity=0.5, known_as_of=NAIVE, db=session
        )
    assert exc.value.status_code == 422
    assert exc.value.detail == "known_as_of must be timezone-aware (UTC)"


async def test_supersedes_future_known_as_of_is_422(session: AsyncSession) -> None:
    with pytest.raises(HTTPException) as exc:
        await get_supersedes_suggestions(
            document_id=1, min_similarity=0.5, known_as_of=FUTURE, db=session
        )
    assert exc.value.status_code == 422
    assert exc.value.detail == "known_as_of must not be in the future"


# ---------------------------------------------------------------------------
# HTTP 422 surface (TestClient, fake-session pattern from tests/test_api.py)
# ---------------------------------------------------------------------------


class _FakeResult:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value

    def scalar(self) -> Any:
        return self.value

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> Any:
        return self.value if isinstance(self.value, list) else []


class _FakeSession:
    """Queued-results session; validation tests never reach execute()."""

    def __init__(self) -> None:
        self.results: list[Any] = []
        self.info: dict[str, Any] = {}

    async def execute(self, *_a: Any, **_k: Any) -> _FakeResult:
        return _FakeResult(self.results.pop(0))


@pytest.fixture
def client() -> Any:
    """TestClient over a fake session (validation fails before any query)."""
    from palimpsesto.db.session import get_db

    fake = _FakeSession()

    async def _db() -> Any:
        yield fake

    app.dependency_overrides[get_db] = _db
    test_client = TestClient(app, raise_server_exceptions=False)
    test_client.fake_session = fake  # type: ignore[attr-defined]
    yield test_client
    app.dependency_overrides.clear()


def test_http_diff_get_rejects_naive(client: TestClient) -> None:
    response = client.get(
        "/diff",
        params={
            "doc": 1,
            "from_version": 1,
            "to_version": 2,
            "known_as_of": "2024-01-01T00:00:00",
        },
    )
    assert response.status_code == 422


def test_http_diff_get_rejects_future(client: TestClient) -> None:
    response = client.get(
        "/diff",
        params={
            "doc": 1,
            "from_version": 1,
            "to_version": 2,
            "known_as_of": FUTURE.isoformat(),
        },
    )
    assert response.status_code == 422


def test_http_diff_post_rejects_naive(client: TestClient) -> None:
    response = client.post(
        "/diff",
        json={
            "document_id": 1,
            "from_version": 1,
            "to_version": 2,
            "known_as_of": "2024-01-01T00:00:00",
        },
    )
    assert response.status_code == 422


def test_http_diff_post_rejects_future(client: TestClient) -> None:
    response = client.post(
        "/diff",
        json={
            "document_id": 1,
            "from_version": 1,
            "to_version": 2,
            "known_as_of": FUTURE.isoformat(),
        },
    )
    assert response.status_code == 422


def test_http_contradictions_rejects_naive(client: TestClient) -> None:
    response = client.get("/contradictions", params={"known_as_of": "2024-01-01T00:00:00"})
    assert response.status_code == 422


def test_http_contradictions_rejects_future(client: TestClient) -> None:
    response = client.get("/contradictions", params={"known_as_of": FUTURE.isoformat()})
    assert response.status_code == 422


def test_http_supersedes_rejects_naive(client: TestClient) -> None:
    response = client.get("/supersedes/suggestions", params={"known_as_of": "2024-01-01T00:00:00"})
    assert response.status_code == 422


def test_http_supersedes_rejects_future(client: TestClient) -> None:
    response = client.get("/supersedes/suggestions", params={"known_as_of": FUTURE.isoformat()})
    assert response.status_code == 422

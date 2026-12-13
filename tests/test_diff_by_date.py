"""Date-based diff resolution (``as_of_a``/``as_of_b`` on ``/diff``).

Real-SQLite ``session`` + direct route-function calls pin the
valid-time resolution (half-open boundaries, overlap tie-break,
``revogada`` exclusion, ``known_as_of`` composition) and every 422
selection message; ``DiffRequest`` model tests and one TestClient 422
pin the POST surface; CLI tests use the fake-session/monkeypatched
endpoint pattern from ``tests/test_cli_commands.py``. Semantics per
the addendum in ``docs/adr/0003-known-as-of-reads.md``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from typer.testing import CliRunner

from palimpsesto.api.main import app
from palimpsesto.api.routes.diff import diff, diff_post
from palimpsesto.api.schemas import DiffRequest
from palimpsesto.cli import main as cli_main
from palimpsesto.cli.main import app as cli_app
from palimpsesto.db.models import Document, DocumentVersion, VersionStatus

JAN_2023 = datetime(2023, 1, 1, tzinfo=UTC)


def _version(
    doc_id: int,
    version_no: int,
    valid_from: date,
    valid_to: date | None,
    *,
    known_from: datetime = JAN_2023,
    known_to: datetime | None = None,
    status: VersionStatus = VersionStatus.VIGENTE,
) -> DocumentVersion:
    return DocumentVersion(
        document_id=doc_id,
        version_no=version_no,
        content_hash=f"{version_no:064d}",
        valid_from=valid_from,
        valid_to=valid_to,
        known_from=known_from,
        known_to=known_to,
        status=status,
    )


async def _seed_chain(
    session: AsyncSession,
    *,
    v2_status: VersionStatus = VersionStatus.VIGENTE,
) -> tuple[int, DocumentVersion, DocumentVersion, DocumentVersion]:
    """v1 [2023, 2024), v2 [2024, 2025), v3 [2025, open)."""
    doc = Document(title="Date diff doc")
    session.add(doc)
    await session.flush()
    v1 = _version(doc.id, 1, date(2023, 1, 1), date(2024, 1, 1))
    v2 = _version(doc.id, 2, date(2024, 1, 1), date(2025, 1, 1), status=v2_status)
    v3 = _version(doc.id, 3, date(2025, 1, 1), None)
    session.add_all([v1, v2, v3])
    await session.flush()
    return doc.id, v1, v2, v3


async def _seed_known_chain(
    session: AsyncSession,
    *,
    v1_known_to: datetime | None = None,
) -> tuple[int, DocumentVersion, DocumentVersion, DocumentVersion]:
    """Chain whose v2 is believed only from 2024-06-01 onwards."""
    doc = Document(title="Date diff known doc")
    session.add(doc)
    await session.flush()
    v1 = _version(doc.id, 1, date(2023, 1, 1), date(2024, 1, 1), known_to=v1_known_to)
    v2 = _version(
        doc.id,
        2,
        date(2024, 1, 1),
        date(2025, 1, 1),
        known_from=datetime(2024, 6, 1, tzinfo=UTC),
    )
    v3 = _version(
        doc.id,
        3,
        date(2025, 1, 1),
        None,
        known_from=datetime(2025, 1, 1, tzinfo=UTC),
    )
    session.add_all([v1, v2, v3])
    await session.flush()
    return doc.id, v1, v2, v3


# ---------------------------------------------------------------------------
# Date-mode resolution (direct diff() calls)
# ---------------------------------------------------------------------------


async def test_date_mode_resolves_versions_in_force(session: AsyncSession) -> None:
    doc_id, v1, v2, v3 = await _seed_chain(session)
    response = await diff(
        doc=doc_id,
        as_of_a=date(2023, 6, 15),
        as_of_b=date(2024, 6, 15),
        db=session,
    )
    assert response.version_a.id == v1.id
    assert response.version_b.id == v2.id

    response = await diff(
        doc=doc_id,
        as_of_a=date(2024, 6, 15),
        as_of_b=date(2030, 6, 15),
        known_as_of=None,
        db=session,
    )
    assert response.version_a.id == v2.id
    assert response.version_b.id == v3.id


async def test_date_mode_version_number_call_shape_still_works(session: AsyncSession) -> None:
    # Existing direct-call shape (numbers + explicit known_as_of) is unchanged.
    doc_id, v1, v2, _v3 = await _seed_chain(session)
    response = await diff(doc=doc_id, from_version=1, to_version=2, known_as_of=None, db=session)
    assert response.version_a.id == v1.id
    assert response.version_b.id == v2.id


async def test_date_mode_valid_from_is_inclusive(session: AsyncSession) -> None:
    # as_of == valid_from resolves that version (both boundaries pinned).
    doc_id, _v1, v2, v3 = await _seed_chain(session)
    response = await diff(
        doc=doc_id,
        as_of_a=date(2024, 1, 1),
        as_of_b=date(2025, 1, 1),
        db=session,
    )
    assert response.version_a.id == v2.id
    assert response.version_b.id == v3.id


async def test_date_mode_valid_to_is_exclusive(session: AsyncSession) -> None:
    # Day before valid_to still resolves the old version; on valid_to, the next.
    doc_id, v1, v2, _v3 = await _seed_chain(session)
    before = await diff(
        doc=doc_id,
        as_of_a=date(2023, 12, 31),
        as_of_b=date(2024, 1, 1),
        db=session,
    )
    assert before.version_a.id == v1.id
    assert before.version_b.id == v2.id


async def test_date_mode_no_version_valid_is_404(session: AsyncSession) -> None:
    doc_id, _v1, _v2, _v3 = await _seed_chain(session)
    with pytest.raises(HTTPException) as exc:
        await diff(
            doc=doc_id,
            as_of_a=date(2022, 6, 15),
            as_of_b=date(2023, 6, 15),
            db=session,
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "No version valid at the requested date"


async def test_date_mode_no_version_valid_for_b_is_404(session: AsyncSession) -> None:
    doc_id, _v1, _v2, _v3 = await _seed_chain(session)
    with pytest.raises(HTTPException) as exc:
        await diff(
            doc=doc_id,
            as_of_a=date(2023, 6, 15),
            as_of_b=date(2022, 6, 15),
            db=session,
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "No version valid at the requested date"


async def test_date_mode_overlap_later_valid_from_wins(session: AsyncSession) -> None:
    doc = Document(title="Date diff overlap doc")
    session.add(doc)
    await session.flush()
    v1 = _version(doc.id, 1, date(2023, 1, 1), date(2024, 6, 1))
    v2 = _version(doc.id, 2, date(2023, 6, 1), date(2024, 6, 1))
    v3 = _version(doc.id, 3, date(2024, 6, 1), None)
    session.add_all([v1, v2, v3])
    await session.flush()

    # 2023-09-01 is covered by both v1 and v2; the later valid_from wins.
    response = await diff(
        doc=doc.id,
        as_of_a=date(2023, 9, 1),
        as_of_b=date(2024, 9, 1),
        db=session,
    )
    assert response.version_a.id == v2.id
    assert response.version_b.id == v3.id


async def test_date_mode_same_valid_from_higher_version_no_wins(session: AsyncSession) -> None:
    doc = Document(title="Date diff same-start doc")
    session.add(doc)
    await session.flush()
    v1 = _version(doc.id, 1, date(2023, 1, 1), date(2024, 1, 1))
    v2 = _version(doc.id, 2, date(2023, 1, 1), date(2024, 1, 1))
    v3 = _version(doc.id, 3, date(2024, 1, 1), None)
    session.add_all([v1, v2, v3])
    await session.flush()

    response = await diff(
        doc=doc.id,
        as_of_a=date(2023, 6, 1),
        as_of_b=date(2024, 6, 1),
        db=session,
    )
    assert response.version_a.id == v2.id
    assert response.version_b.id == v3.id


async def test_date_mode_revoked_only_covering_version_is_404(session: AsyncSession) -> None:
    doc_id, _v1, _v2, _v3 = await _seed_chain(session, v2_status=VersionStatus.REVOGADA)
    with pytest.raises(HTTPException) as exc:
        await diff(
            doc=doc_id,
            as_of_a=date(2024, 6, 15),
            as_of_b=date(2025, 6, 15),
            db=session,
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "No version valid at the requested date"


async def test_version_mode_revoked_version_still_diffable(session: AsyncSession) -> None:
    # Explicit numbers remain a deliberate content comparison, revoked or not.
    doc_id, _v1, v2, v3 = await _seed_chain(session, v2_status=VersionStatus.REVOGADA)
    response = await diff(doc=doc_id, from_version=2, to_version=3, known_as_of=None, db=session)
    assert response.version_a.id == v2.id
    assert response.version_b.id == v3.id


async def test_date_mode_known_as_of_excludes_not_yet_known(session: AsyncSession) -> None:
    doc_id, _v1, _v2, _v3 = await _seed_known_chain(session)
    # 2024-06-15 is inside v2's valid window, but at 2024-01-15 v2 was
    # not known yet, so no believed version covers the date.
    with pytest.raises(HTTPException) as exc:
        await diff(
            doc=doc_id,
            as_of_a=date(2023, 6, 15),
            as_of_b=date(2024, 6, 15),
            known_as_of=datetime(2024, 1, 15, tzinfo=UTC),
            db=session,
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "No version valid at the requested date"


async def test_date_mode_known_as_of_covering_succeeds(session: AsyncSession) -> None:
    doc_id, v1, v2, _v3 = await _seed_known_chain(session)
    response = await diff(
        doc=doc_id,
        as_of_a=date(2023, 6, 15),
        as_of_b=date(2024, 6, 15),
        known_as_of=datetime(2024, 7, 1, tzinfo=UTC),
        db=session,
    )
    assert response.version_a.id == v1.id
    assert response.version_b.id == v2.id


async def test_date_mode_known_as_of_closed_belief_is_404(session: AsyncSession) -> None:
    closed = datetime(2024, 6, 1, tzinfo=UTC)
    doc_id, _v1, _v2, _v3 = await _seed_known_chain(session, v1_known_to=closed)
    # v1's belief closed at 2024-06-01 (exclusive), so at 2024-07-01 the
    # 2023 date has no believed resolution.
    with pytest.raises(HTTPException) as exc:
        await diff(
            doc=doc_id,
            as_of_a=date(2023, 6, 15),
            as_of_b=date(2024, 6, 15),
            known_as_of=datetime(2024, 7, 1, tzinfo=UTC),
            db=session,
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "No version valid at the requested date"


# ---------------------------------------------------------------------------
# Selection validation: direct diff() 422 messages
# ---------------------------------------------------------------------------

_BOTH = "provide either version numbers or as_of dates, not both"
_FROM_TO = "from_version and to_version must be provided together"
_AS_OF = "as_of_a and as_of_b must be provided together"
_NEITHER = "provide from_version/to_version or as_of_a/as_of_b"

_SELECTION_CASES: list[tuple[dict[str, Any], str]] = [
    (
        {
            "from_version": 1,
            "to_version": 2,
            "as_of_a": date(2023, 6, 1),
            "as_of_b": date(2024, 6, 1),
        },
        _BOTH,
    ),
    (
        {"from_version": 1, "to_version": 2, "as_of_a": date(2023, 6, 1)},
        _AS_OF,
    ),
    (
        {"from_version": 1, "as_of_a": date(2023, 6, 1), "as_of_b": date(2024, 6, 1)},
        _FROM_TO,
    ),
    ({"from_version": 1}, _FROM_TO),
    ({"as_of_a": date(2023, 6, 1)}, _AS_OF),
    ({}, _NEITHER),
]


@pytest.mark.parametrize(("kwargs", "detail"), _SELECTION_CASES)
async def test_diff_selection_validation_is_422(
    session: AsyncSession, kwargs: dict[str, Any], detail: str
) -> None:
    with pytest.raises(HTTPException) as exc:
        await diff(doc=1, known_as_of=None, db=session, **kwargs)
    assert exc.value.status_code == 422
    assert exc.value.detail == detail


# ---------------------------------------------------------------------------
# POST schema (DiffRequest) + delegation
# ---------------------------------------------------------------------------


def test_diff_request_date_mode_is_valid() -> None:
    request = DiffRequest(document_id=1, as_of_a=date(2023, 6, 1), as_of_b=date(2024, 6, 1))
    assert request.from_version is None
    assert request.to_version is None
    assert request.as_of_a == date(2023, 6, 1)
    assert request.as_of_b == date(2024, 6, 1)


def test_diff_request_version_mode_defaults_dates_none() -> None:
    request = DiffRequest(document_id=1, from_version=1, to_version=2)
    assert request.as_of_a is None
    assert request.as_of_b is None


@pytest.mark.parametrize(("kwargs", "detail"), _SELECTION_CASES)
def test_diff_request_selection_validation(kwargs: dict[str, Any], detail: str) -> None:
    with pytest.raises(ValidationError) as exc:
        DiffRequest(document_id=1, **kwargs)
    assert detail in str(exc.value)


async def test_diff_post_delegates_date_mode(session: AsyncSession) -> None:
    doc_id, v1, v2, _v3 = await _seed_chain(session)
    response = await diff_post(
        request=DiffRequest(
            document_id=doc_id,
            as_of_a=date(2023, 6, 15),
            as_of_b=date(2024, 6, 15),
        ),
        db=session,
    )
    assert response.version_a.id == v1.id
    assert response.version_b.id == v2.id


# ---------------------------------------------------------------------------
# HTTP 422 surface (TestClient, fake-session pattern from test_known_as_of_reads)
# ---------------------------------------------------------------------------


class _FakeSession:
    """Queued-results session; validation tests never reach execute()."""

    def __init__(self) -> None:
        self.results: list[Any] = []
        self.info: dict[str, Any] = {}

    async def execute(self, *_a: Any, **_k: Any) -> Any:
        return self.results.pop(0)


@pytest.fixture
def client() -> Any:
    """TestClient over a fake session (validation fails before any query)."""
    from palimpsesto.db.session import get_db

    fake = _FakeSession()

    async def _db() -> Any:
        yield fake

    app.dependency_overrides[get_db] = _db
    test_client = TestClient(app, raise_server_exceptions=False)
    yield test_client
    app.dependency_overrides.clear()


def test_http_diff_get_both_pairs_is_422(client: TestClient) -> None:
    response = client.get(
        "/diff",
        params={
            "doc": 1,
            "from_version": 1,
            "to_version": 2,
            "as_of_a": "2024-01-01",
            "as_of_b": "2024-06-01",
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"] == _BOTH


def test_http_diff_get_neither_pair_is_422(client: TestClient) -> None:
    response = client.get("/diff", params={"doc": 1})
    assert response.status_code == 422
    assert response.json()["detail"] == _NEITHER


def test_http_diff_post_both_pairs_is_422(client: TestClient) -> None:
    response = client.post(
        "/diff",
        json={
            "document_id": 1,
            "from_version": 1,
            "to_version": 2,
            "as_of_a": "2024-01-01",
            "as_of_b": "2024-06-01",
        },
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# CLI (fake-session pattern from tests/test_cli_commands.py)
# ---------------------------------------------------------------------------


class _CM:
    def __init__(self, session: Any) -> None:
        self.session = session

    async def __aenter__(self) -> Any:
        return self.session

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _FakeDB:
    def __init__(self, session: Any) -> None:
        self.session_obj = session

    def session(self, *_a: Any, **_k: Any) -> _CM:
        return _CM(self.session_obj)


class _ExecuteResult:
    def __init__(self, value: Any = None) -> None:
        self._value = value

    def scalar_one_or_none(self) -> Any:
        return self._value


class _Session:
    def __init__(self, doc: Any = None) -> None:
        self.doc = doc

    async def execute(self, *_a: Any, **_k: Any) -> _ExecuteResult:
        return _ExecuteResult(self.doc)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _use_db(monkeypatch: pytest.MonkeyPatch, session: Any) -> None:
    monkeypatch.setattr(cli_main, "db", _FakeDB(session))


def _diff_response() -> SimpleNamespace:
    return SimpleNamespace(
        version_a=SimpleNamespace(version_no=1),
        version_b=SimpleNamespace(version_no=2),
        summary="ok",
        changes=[
            SimpleNamespace(
                section_a=None,
                section_b="s",
                change_type="alterada",
                description="d",
                similarity=None,
                nli_score=None,
                nli_ab="entailment",
                nli_ba=None,
                nli_available=True,
                nli_status="ok",
                alignment_mode="semantic",
                summary=None,
            )
        ],
    )


def test_cli_diff_date_mode_success(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, _Session(doc=SimpleNamespace(id=1)))
    captured: dict[str, Any] = {}

    async def _ok(**kw: Any) -> Any:
        captured.update(kw)
        return _diff_response()

    monkeypatch.setattr("palimpsesto.api.routes.diff.diff", _ok)
    result = runner.invoke(
        cli_app,
        ["diff", "D", "--as-of-a", "2023-06-15", "--as-of-b", "2024-06-15"],
    )
    assert result.exit_code == 0
    assert captured["doc"] == 1
    assert captured["from_version"] is None
    assert captured["to_version"] is None
    assert captured["as_of_a"] == date(2023, 6, 15)
    assert captured["as_of_b"] == date(2024, 6, 15)
    assert captured["known_as_of"] is None


def test_cli_diff_date_mode_passes_known_as_of(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_db(monkeypatch, _Session(doc=SimpleNamespace(id=1)))
    captured: dict[str, Any] = {}

    async def _ok(**kw: Any) -> Any:
        captured.update(kw)
        return _diff_response()

    monkeypatch.setattr("palimpsesto.api.routes.diff.diff", _ok)
    result = runner.invoke(
        cli_app,
        [
            "diff",
            "D",
            "--as-of-a",
            "2023-06-15",
            "--as-of-b",
            "2024-06-15",
            "--known-as-of",
            "2024-07-01T00:00:00+00:00",
        ],
    )
    assert result.exit_code == 0
    assert captured["known_as_of"] == datetime(2024, 7, 1, tzinfo=UTC)


def test_cli_diff_both_pairs_exit1(runner: CliRunner) -> None:
    result = runner.invoke(
        cli_app,
        [
            "diff",
            "D",
            "--from",
            "1",
            "--to",
            "2",
            "--as-of-a",
            "2024-01-01",
            "--as-of-b",
            "2024-06-01",
        ],
    )
    assert result.exit_code == 1
    assert _BOTH in result.stdout


def test_cli_diff_neither_pair_exit1(runner: CliRunner) -> None:
    result = runner.invoke(cli_app, ["diff", "D"])
    assert result.exit_code == 1
    assert _NEITHER in result.stdout


def test_cli_diff_from_only_exit1(runner: CliRunner) -> None:
    result = runner.invoke(cli_app, ["diff", "D", "--from", "1"])
    assert result.exit_code == 1
    assert _FROM_TO in result.stdout


def test_cli_diff_as_of_a_only_exit1(runner: CliRunner) -> None:
    result = runner.invoke(cli_app, ["diff", "D", "--as-of-a", "2024-01-01"])
    assert result.exit_code == 1
    assert _AS_OF in result.stdout

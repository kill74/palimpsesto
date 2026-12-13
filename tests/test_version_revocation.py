"""Tests for the operator-driven version lifecycle (revogada).

Pins the §6 transitions nothing produced before: revoke is a
status-only withdrawal (``valid_to``/knowledge interval untouched)
allowed from ``agendada``/``vigente`` -- ``substituida`` is terminal,
already-revoked is an idempotent no-op -- and reactivate restores the
date-derived status ingestion itself would assign. Also pins the
pipeline guard: closing a revoked predecessor on a later ingest must
never overwrite ``revogada`` back to ``substituida``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession
from typer.testing import CliRunner

from palimpsesto.api.main import app
from palimpsesto.cli import main as cli_main
from palimpsesto.cli.main import app as cli_app
from palimpsesto.db.models import Document, DocumentVersion, VersionStatus
from palimpsesto.ingest.pipeline import IngestionPipeline
from palimpsesto.ingest.states import (
    InvalidVersionTransitionError,
    derive_version_status,
    reactivate_status,
    revoke_status,
)

TODAY = date(2026, 12, 13)
NOW = datetime(2026, 12, 13, tzinfo=UTC)


# --- Pure state machine ---------------------------------------------------


class TestDeriveVersionStatus:
    def test_future_valid_from_is_agendada(self) -> None:
        assert derive_version_status(date(2027, 1, 1), None, TODAY) == VersionStatus.AGENDADA

    def test_reached_valid_to_is_substituida(self) -> None:
        assert derive_version_status(date(2024, 1, 1), TODAY, TODAY) == VersionStatus.SUBSTITUIDA

    def test_open_ended_current_is_vigente(self) -> None:
        assert derive_version_status(date(2024, 1, 1), None, TODAY) == VersionStatus.VIGENTE

    def test_valid_from_today_is_vigente_not_agendada(self) -> None:
        assert derive_version_status(TODAY, None, TODAY) == VersionStatus.VIGENTE

    def test_unreached_valid_to_is_vigente(self) -> None:
        assert (
            derive_version_status(date(2024, 1, 1), date(2027, 1, 1), TODAY)
            == VersionStatus.VIGENTE
        )


class TestRevokeStatus:
    @pytest.mark.parametrize("current", [VersionStatus.AGENDADA, VersionStatus.VIGENTE])
    def test_revocable_states_become_revogada(self, current: VersionStatus) -> None:
        assert revoke_status(current) == VersionStatus.REVOGADA

    def test_already_revoked_is_idempotent_noop(self) -> None:
        assert revoke_status(VersionStatus.REVOGADA) == VersionStatus.REVOGADA

    def test_substituida_is_terminal(self) -> None:
        with pytest.raises(InvalidVersionTransitionError, match="substituida -> revogada"):
            revoke_status(VersionStatus.SUBSTITUIDA)


class TestReactivateStatus:
    def test_revoked_current_version_returns_vigente(self) -> None:
        assert (
            reactivate_status(VersionStatus.REVOGADA, date(2024, 1, 1), None, TODAY)
            == VersionStatus.VIGENTE
        )

    def test_revoked_future_version_returns_agendada(self) -> None:
        assert (
            reactivate_status(VersionStatus.REVOGADA, date(2027, 1, 1), None, TODAY)
            == VersionStatus.AGENDADA
        )

    def test_revoked_ended_version_returns_substituida(self) -> None:
        assert (
            reactivate_status(VersionStatus.REVOGADA, date(2023, 1, 1), date(2024, 1, 1), TODAY)
            == VersionStatus.SUBSTITUIDA
        )

    @pytest.mark.parametrize(
        "current", [VersionStatus.AGENDADA, VersionStatus.VIGENTE, VersionStatus.SUBSTITUIDA]
    )
    def test_non_revoked_cannot_reactivate(self, current: VersionStatus) -> None:
        with pytest.raises(InvalidVersionTransitionError, match="reactivated"):
            reactivate_status(current, date(2024, 1, 1), None, TODAY)


# --- Pipeline against a real (SQLite) session ------------------------------


async def _make_version(
    session: AsyncSession,
    *,
    status: VersionStatus,
    valid_from: date,
    valid_to: date | None = None,
    title: str = "Regulamento",
    version_no: int = 1,
    content_hash: str = "a" * 64,
) -> DocumentVersion:
    document = Document(title=title)
    session.add(document)
    await session.flush()
    version = DocumentVersion(
        document_id=document.id,
        version_no=version_no,
        content_hash=content_hash,
        valid_from=valid_from,
        valid_to=valid_to,
        status=status,
        known_from=datetime(2024, 1, 1, tzinfo=UTC),
    )
    session.add(version)
    await session.flush()
    return version


class TestPipelineRevokeReactivate:
    async def test_revoke_vigente_flushes_revogada_only(self, session: AsyncSession) -> None:
        version = await _make_version(
            session, status=VersionStatus.VIGENTE, valid_from=date(2024, 1, 1)
        )
        await IngestionPipeline(session).revoke_version(version)
        await session.refresh(version)
        assert version.status == VersionStatus.REVOGADA
        # Status-only withdrawal: validity and belief are untouched,
        # which is what makes reactivation lossless.
        assert version.valid_to is None
        assert version.known_to is None

    async def test_revoke_agendada(self, session: AsyncSession) -> None:
        version = await _make_version(
            session, status=VersionStatus.AGENDADA, valid_from=date(2099, 1, 1)
        )
        await IngestionPipeline(session).revoke_version(version)
        assert version.status == VersionStatus.REVOGADA

    async def test_revoke_substituida_raises_and_keeps_status(self, session: AsyncSession) -> None:
        version = await _make_version(
            session, status=VersionStatus.SUBSTITUIDA, valid_from=date(2023, 1, 1)
        )
        with pytest.raises(InvalidVersionTransitionError):
            await IngestionPipeline(session).revoke_version(version)
        assert version.status == VersionStatus.SUBSTITUIDA

    async def test_reactivate_revogada_restores_derived_vigente(
        self, session: AsyncSession
    ) -> None:
        version = await _make_version(
            session, status=VersionStatus.REVOGADA, valid_from=date(2024, 1, 1)
        )
        await IngestionPipeline(session).reactivate_version(version)
        assert version.status == VersionStatus.VIGENTE

    async def test_reactivate_ended_revogada_restores_substituida(
        self, session: AsyncSession
    ) -> None:
        version = await _make_version(
            session,
            status=VersionStatus.REVOGADA,
            valid_from=date(2023, 1, 1),
            valid_to=date(2024, 1, 1),
        )
        await IngestionPipeline(session).reactivate_version(version)
        assert version.status == VersionStatus.SUBSTITUIDA

    async def test_reactivate_non_revoked_raises(self, session: AsyncSession) -> None:
        version = await _make_version(
            session, status=VersionStatus.VIGENTE, valid_from=date(2024, 1, 1)
        )
        with pytest.raises(InvalidVersionTransitionError):
            await IngestionPipeline(session).reactivate_version(version)
        assert version.status == VersionStatus.VIGENTE


class TestClosePreviousKeepsRevoked:
    async def _close_with_successor(
        self, session: AsyncSession, predecessor: DocumentVersion
    ) -> DocumentVersion:
        successor = DocumentVersion(
            document_id=predecessor.document_id,
            version_no=2,
            content_hash="b" * 64,
            valid_from=date(2025, 1, 1),
            valid_to=None,
            status=VersionStatus.AGENDADA,
            known_from=NOW,
        )
        await IngestionPipeline(session)._close_previous_version(successor)
        return successor

    async def test_revoked_predecessor_stays_revoked_but_belief_closes(
        self, session: AsyncSession
    ) -> None:
        predecessor = await _make_version(
            session, status=VersionStatus.REVOGADA, valid_from=date(2024, 1, 1)
        )
        successor = await self._close_with_successor(session, predecessor)
        await session.refresh(predecessor)
        assert predecessor.status == VersionStatus.REVOGADA
        assert predecessor.known_to is not None
        assert successor.supersedes_id == predecessor.id

    async def test_vigente_predecessor_still_becomes_substituida(
        self, session: AsyncSession
    ) -> None:
        predecessor = await _make_version(
            session, status=VersionStatus.VIGENTE, valid_from=date(2024, 1, 1)
        )
        await self._close_with_successor(session, predecessor)
        await session.refresh(predecessor)
        assert predecessor.status == VersionStatus.SUBSTITUIDA
        assert predecessor.known_to is not None


# --- API --------------------------------------------------------------------


class _FakeResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one_or_none(self) -> Any:
        return self._value


class _FakeSession:
    """Queue-backed session: one queued version per execute()."""

    def __init__(self, version: Any) -> None:
        self._version = version
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        """Record added rows (the pipeline's audit write lands here)."""
        self.added.append(obj)

    async def execute(self, *_a: Any, **_k: Any) -> _FakeResult:
        return _FakeResult(self._version)

    async def flush(self) -> None:
        return None


def _orm_version(status: VersionStatus) -> DocumentVersion:
    version = DocumentVersion(
        document_id=11,
        version_no=2,
        content_hash="c" * 64,
        valid_from=date(2024, 1, 1),
        valid_to=None,
        status=status,
        raw_path=None,
    )
    version.id = 7
    version.ingested_at = NOW
    return version


@pytest.fixture
def make_client() -> Any:
    """Factory: TestClient whose get_db yields one queued version row."""
    from palimpsesto.db.session import get_db

    clients: list[TestClient] = []

    def _make(version: Any) -> TestClient:
        fake = _FakeSession(version)

        async def _db() -> Any:
            yield fake

        app.dependency_overrides[get_db] = _db
        client = TestClient(app, raise_server_exceptions=False)
        clients.append(client)
        return client

    yield _make
    app.dependency_overrides.clear()
    for client in clients:
        client.close()


class TestRevokeReactivateEndpoints:
    def test_revoke_vigente_returns_revogada(self, make_client: Any) -> None:
        version = _orm_version(VersionStatus.VIGENTE)
        response = make_client(version).post("/documents/11/versions/7/revoke")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "revogada"
        assert body["version_no"] == 2
        assert version.status == VersionStatus.REVOGADA

    def test_revoke_substituida_is_409(self, make_client: Any) -> None:
        version = _orm_version(VersionStatus.SUBSTITUIDA)
        response = make_client(version).post("/documents/11/versions/7/revoke")
        assert response.status_code == 409
        assert version.status == VersionStatus.SUBSTITUIDA

    def test_revoke_already_revoked_is_idempotent_200(self, make_client: Any) -> None:
        version = _orm_version(VersionStatus.REVOGADA)
        response = make_client(version).post("/documents/11/versions/7/revoke")
        assert response.status_code == 200
        assert response.json()["status"] == "revogada"

    def test_reactivate_revogada_returns_derived_vigente(self, make_client: Any) -> None:
        version = _orm_version(VersionStatus.REVOGADA)
        response = make_client(version).post("/documents/11/versions/7/reactivate")
        assert response.status_code == 200
        assert response.json()["status"] == "vigente"

    def test_reactivate_vigente_is_409(self, make_client: Any) -> None:
        version = _orm_version(VersionStatus.VIGENTE)
        response = make_client(version).post("/documents/11/versions/7/reactivate")
        assert response.status_code == 409

    def test_unknown_version_is_404(self, make_client: Any) -> None:
        response = make_client(None).post("/documents/11/versions/7/revoke")
        assert response.status_code == 404


# --- CLI --------------------------------------------------------------------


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


class _QueueSession:
    """execute() hands out queued scalar_one_or_none() results in order."""

    def __init__(self, results: list[Any]) -> None:
        self._results = list(results)

    async def execute(self, *_a: Any, **_k: Any) -> Any:
        value = self._results.pop(0)
        return SimpleNamespace(scalar_one_or_none=lambda: value)


class _FakePipeline:
    """Real transition logic over fake version rows."""

    def __init__(self, session: Any) -> None:
        self.session = session

    async def revoke_version(self, version: Any, actor: str = "pipeline") -> Any:
        self.last_actor = actor
        version.status = revoke_status(version.status)
        return version

    async def reactivate_version(self, version: Any, actor: str = "pipeline") -> Any:
        self.last_actor = actor
        version.status = reactivate_status(
            version.status, version.valid_from, version.valid_to, date.today()
        )
        return version


def _cli_version(status: VersionStatus) -> SimpleNamespace:
    return SimpleNamespace(
        id=9,
        version_no=2,
        status=status,
        valid_from=date(2024, 1, 1),
        valid_to=None,
    )


def _use_cli_db(monkeypatch: pytest.MonkeyPatch, results: list[Any]) -> _QueueSession:
    session = _QueueSession(results)
    monkeypatch.setattr(cli_main, "db", _FakeDB(session))
    monkeypatch.setattr("palimpsesto.ingest.pipeline.IngestionPipeline", _FakePipeline)
    return session


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


class TestVersionsCli:
    def test_revoke_success(self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
        version = _cli_version(VersionStatus.VIGENTE)
        _use_cli_db(monkeypatch, [SimpleNamespace(id=5), version])
        result = runner.invoke(cli_app, ["versions", "revoke", "Regulamento", "--version", "2"])
        assert result.exit_code == 0
        assert "revoke -> revogada" in result.stdout
        assert version.status == VersionStatus.REVOGADA

    def test_reactivate_success(self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
        version = _cli_version(VersionStatus.REVOGADA)
        _use_cli_db(monkeypatch, [SimpleNamespace(id=5), version])
        result = runner.invoke(cli_app, ["versions", "reactivate", "Regulamento", "--version", "2"])
        assert result.exit_code == 0
        assert "reactivate -> vigente" in result.stdout
        assert version.status == VersionStatus.VIGENTE

    def test_document_not_found_exits_1(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use_cli_db(monkeypatch, [None])
        result = runner.invoke(cli_app, ["versions", "revoke", "Inexistente", "--version", "2"])
        assert result.exit_code == 1
        assert "Document not found" in result.stdout

    def test_version_not_found_exits_1(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use_cli_db(monkeypatch, [SimpleNamespace(id=5), None])
        result = runner.invoke(cli_app, ["versions", "revoke", "Regulamento", "--version", "9"])
        assert result.exit_code == 1
        assert "Version 9 not found" in result.stdout

    def test_invalid_transition_exits_1(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        version = _cli_version(VersionStatus.SUBSTITUIDA)
        _use_cli_db(monkeypatch, [SimpleNamespace(id=5), version])
        result = runner.invoke(cli_app, ["versions", "revoke", "Regulamento", "--version", "2"])
        assert result.exit_code == 1
        assert "substituida -> revogada" in result.stdout
        assert version.status == VersionStatus.SUBSTITUIDA


class TestRequestActor:
    """Audit actor resolution for the revoke/reactivate routes."""

    def test_principal_subject_wins(self) -> None:
        from palimpsesto.api.routes.documents import _request_actor

        request = SimpleNamespace(
            state=SimpleNamespace(principal=SimpleNamespace(subject="maria@example.pt"))
        )
        assert _request_actor(request) == "maria@example.pt"

    def test_empty_subject_falls_back_to_api(self) -> None:
        from palimpsesto.api.routes.documents import _request_actor

        request = SimpleNamespace(state=SimpleNamespace(principal=SimpleNamespace(subject="")))
        assert _request_actor(request) == "api"

    def test_missing_principal_falls_back_to_api(self) -> None:
        from palimpsesto.api.routes.documents import _request_actor

        assert _request_actor(SimpleNamespace(state=SimpleNamespace())) == "api"

    def test_missing_state_falls_back_to_api(self) -> None:
        from palimpsesto.api.routes.documents import _request_actor

        assert _request_actor(SimpleNamespace()) == "api"

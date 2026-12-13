"""Tests for the `documents` CLI sub-typer (list/show/timeline).

Follows the fake-session pattern of ``tests/test_cli_commands.py``: the
CLI's ``db`` is replaced with a queue-backed fake session whose
``execute()`` hands out queued results (document lookup first, then the
versions select for show/timeline; the paired ``(document, count)``
rows for list).
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from palimpsesto.cli import main as cli_main
from palimpsesto.cli.main import app
from palimpsesto.db.models import VersionStatus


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


class _FakeResult:
    """One queued execute() result: scalar lookup + ``.all()`` rows."""

    def __init__(
        self,
        *,
        scalar: Any = None,
        rows: list[Any] | None = None,
    ) -> None:
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class _FakeSession:
    """execute() hands out queued results in order."""

    def __init__(self, results: list[_FakeResult]) -> None:
        self._results = list(results)

    async def execute(self, *_a: Any, **_k: Any) -> _FakeResult:
        return self._results.pop(0)


def _use_db(monkeypatch: pytest.MonkeyPatch, results: list[_FakeResult]) -> None:
    monkeypatch.setattr(cli_main, "db", _FakeDB(_FakeSession(results)))


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _document() -> SimpleNamespace:
    return SimpleNamespace(id=5, title="Regulamento de Férias")


def _versions() -> list[SimpleNamespace]:
    return [
        SimpleNamespace(
            version_no=1,
            status=VersionStatus.SUBSTITUIDA,
            valid_from=date(2024, 1, 1),
            valid_to=date(2025, 1, 1),
            known_from=date(2024, 1, 1),
            known_to=date(2025, 1, 1),
        ),
        SimpleNamespace(
            version_no=2,
            status=VersionStatus.VIGENTE,
            valid_from=date(2025, 1, 1),
            valid_to=None,
            known_from=date(2025, 1, 1),
            known_to=None,
        ),
    ]


def test_documents_list_success(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(
        monkeypatch,
        [
            _FakeResult(
                rows=[
                    (_document(), 3),
                    (SimpleNamespace(id=9, title="Vagas"), 0),
                ]
            )
        ],
    )

    result = runner.invoke(app, ["documents", "list"])

    assert result.exit_code == 0
    assert "Regulamento de Férias" in result.stdout
    assert "Vagas" in result.stdout


def test_documents_list_empty(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, [_FakeResult(rows=[])])

    result = runner.invoke(app, ["documents", "list"])

    assert result.exit_code == 0
    assert "No documents found." in result.stdout


def test_documents_show_success(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(
        monkeypatch,
        [
            _FakeResult(scalar=_document()),
            _FakeResult(rows=_versions()),
        ],
    )

    result = runner.invoke(app, ["documents", "show", "Regulamento de Férias"])

    assert result.exit_code == 0
    assert "Regulamento de Férias" in result.stdout
    assert "substituida" in result.stdout
    assert "vigente" in result.stdout
    assert "2024-01-01" in result.stdout
    assert "2025-01-01" in result.stdout


def test_documents_show_not_found(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, [_FakeResult(scalar=None)])

    result = runner.invoke(app, ["documents", "show", "Inexistente"])

    assert result.exit_code == 1
    assert "Document not found" in result.stdout


def test_documents_timeline_success(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(
        monkeypatch,
        [
            _FakeResult(scalar=_document()),
            _FakeResult(rows=_versions()),
        ],
    )

    result = runner.invoke(app, ["documents", "timeline", "Regulamento de Férias"])

    assert result.exit_code == 0
    assert "Regulamento de Férias" in result.stdout
    assert "2024-01-01" in result.stdout
    assert "2025-01-01" in result.stdout


def test_documents_timeline_not_found(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, [_FakeResult(scalar=None)])

    result = runner.invoke(app, ["documents", "timeline", "Inexistente"])

    assert result.exit_code == 1
    assert "Document not found" in result.stdout

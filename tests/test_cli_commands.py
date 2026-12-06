"""Tests for CLI command bodies and display paths (fake DB/endpoints)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from typer.testing import CliRunner

from palimpsesto.api.schemas import (
    AskResponse,
    ContradictionListResponse,
    ContradictionResponse,
)
from palimpsesto.cli import main as cli_main
from palimpsesto.cli.main import app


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

    def scalars(self) -> _ExecuteResult:
        return self

    def all(self) -> list[Any]:
        return []


class _Session:
    def __init__(self, *, raises: bool = False, doc: Any = None) -> None:
        self.raises = raises
        self.doc = doc

    async def execute(self, *_a: Any, **_k: Any) -> _ExecuteResult:
        if self.raises:
            raise RuntimeError("db down")
        return _ExecuteResult(self.doc)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _use_db(monkeypatch: pytest.MonkeyPatch, session: Any) -> None:
    monkeypatch.setattr(cli_main, "db", _FakeDB(session))


def _ask_response() -> AskResponse:
    return AskResponse(
        answer="22 dias úteis.",
        as_of=date(2025, 3, 1),
        confidence="high",
        sources=[],
        warnings=[],
        metadata={"num_results": 0},
    )


def test_health_connected(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, _Session())

    class _Ollama:
        async def health_check(self) -> bool:
            return True

    monkeypatch.setattr("palimpsesto.llm.client.OllamaClient", _Ollama)
    result = runner.invoke(app, ["health"])
    assert result.exit_code == 0
    assert "Database: connected" in result.stdout
    assert "Ollama: connected" in result.stdout


def test_health_db_failure_exits_nonzero(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_db(monkeypatch, _Session(raises=True))
    result = runner.invoke(app, ["health"])
    assert result.exit_code != 0


def test_ask_success(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _fake_ask(**_kw: Any) -> AskResponse:
        return _ask_response()

    monkeypatch.setattr("palimpsesto.api.routes.ask.ask", _fake_ask)
    result = runner.invoke(app, ["ask", "quantos dias?", "--as-of", "2025-03-01"])
    assert result.exit_code == 0
    assert "22 dias úteis." in result.stdout


def test_ask_failure_exits(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _boom(**_kw: Any) -> AskResponse:
        raise RuntimeError("nli down")

    monkeypatch.setattr("palimpsesto.api.routes.ask.ask", _boom)
    result = runner.invoke(app, ["ask", "x"])
    assert result.exit_code == 1
    assert "Ask failed" in result.stdout


def test_diff_document_not_found(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, _Session(doc=None))
    result = runner.invoke(app, ["diff", "Inexistente", "--from", "1", "--to", "2"])
    assert result.exit_code == 1
    assert "Document not found" in result.stdout


def test_contradictions_unknown_action(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())
    result = runner.invoke(app, ["contradictions", "bogus"])
    assert result.exit_code == 1
    assert "Unknown action" in result.stdout


def test_contradictions_confirm_requires_id(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_db(monkeypatch, object())
    result = runner.invoke(app, ["contradictions", "confirm"])
    assert result.exit_code == 1
    assert "--id required" in result.stdout


def test_contradictions_list_success(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())
    now = datetime(2025, 1, 1, tzinfo=UTC)

    async def _fake_list(**_kw: Any) -> ContradictionListResponse:
        return ContradictionListResponse(
            contradictions=[
                ContradictionResponse(
                    id=1,
                    chunk_a_id=1,
                    chunk_b_id=2,
                    nli_score=0.9,
                    status="pendente",
                    created_at=now,
                    updated_at=now,
                )
            ],
            total=1,
        )

    monkeypatch.setattr("palimpsesto.api.routes.contradictions.list_contradictions", _fake_list)
    result = runner.invoke(app, ["contradictions", "list"])
    assert result.exit_code == 0


def test_contradictions_confirm_success(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _fake_update(**_kw: Any) -> None:
        return None

    monkeypatch.setattr("palimpsesto.api.routes.contradictions.update_contradiction", _fake_update)
    result = runner.invoke(app, ["contradictions", "confirm", "--id", "3"])
    assert result.exit_code == 0
    assert "confirmada" in result.stdout

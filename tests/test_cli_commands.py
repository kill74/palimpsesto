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

    async def commit(self) -> None:
        return None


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


# ---------------- ingest / search / diff ----------------


def test_ingest_folder_success(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from types import SimpleNamespace

    _use_db(monkeypatch, object())

    async def _folder(self: Any, **_kw: Any) -> list[Any]:
        return [SimpleNamespace(version_no=1), SimpleNamespace(version_no=2)]

    monkeypatch.setattr("palimpsesto.ingest.pipeline.IngestionPipeline.ingest_folder", _folder)
    result = runner.invoke(
        app,
        [
            "ingest",
            str(tmp_path),
            "--doc",
            "Regulamento",
            "--valid-from",
            "2024-01-01",
            "--valid-to",
            "2025-01-01",
        ],
    )
    assert result.exit_code == 0
    assert "Ingested 2 version(s)" in result.stdout


def test_ingest_document_success(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from types import SimpleNamespace

    _use_db(monkeypatch, object())
    path = tmp_path / "doc.md"
    path.write_text("x", encoding="utf-8")

    async def _doc(self: Any, **_kw: Any) -> Any:
        return SimpleNamespace(version_no=3)

    monkeypatch.setattr("palimpsesto.ingest.pipeline.IngestionPipeline.ingest_document", _doc)
    result = runner.invoke(
        app,
        ["ingest", str(path), "--doc", "D", "--valid-from", "2024-01-01", "--version-no", "3"],
    )
    assert result.exit_code == 0
    assert "Ingested version 3" in result.stdout


def test_ingest_error_exits(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from palimpsesto.ingest.pipeline import IngestionError

    _use_db(monkeypatch, object())

    async def _boom(self: Any, **_kw: Any) -> Any:
        raise IngestionError("bad file")

    monkeypatch.setattr("palimpsesto.ingest.pipeline.IngestionPipeline.ingest_document", _boom)
    path = tmp_path / "doc.md"
    path.write_text("x", encoding="utf-8")
    result = runner.invoke(app, ["ingest", str(path), "--doc", "D", "--valid-from", "2024-01-01"])
    assert result.exit_code == 1
    assert "Ingestion failed: bad file" in result.stdout


def test_search_success_and_failure(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    _use_db(monkeypatch, object())

    async def _ok(**_kw: Any) -> Any:
        return SimpleNamespace(
            total=1,
            results=[
                SimpleNamespace(
                    score=0.9,
                    document_title="D",
                    version_no=1,
                    section=None,
                    text="x" * 100,
                )
            ],
        )

    monkeypatch.setattr("palimpsesto.api.routes.search.search", _ok)
    result = runner.invoke(app, ["search", "prazo", "--as-of", "2025-01-01"])
    assert result.exit_code == 0
    assert "Found 1 results" in result.stdout

    async def _boom(**_kw: Any) -> Any:
        raise RuntimeError("search down")

    monkeypatch.setattr("palimpsesto.api.routes.search.search", _boom)
    failed = runner.invoke(app, ["search", "prazo"])
    assert failed.exit_code == 1
    assert "Search failed" in failed.stdout


def test_search_no_results(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    _use_db(monkeypatch, object())

    async def _empty(**_kw: Any) -> Any:
        return SimpleNamespace(total=0, results=[])

    monkeypatch.setattr("palimpsesto.api.routes.search.search", _empty)
    result = runner.invoke(app, ["search", "nada"])
    assert result.exit_code == 0
    assert "No results found" in result.stdout


def test_diff_success_and_failure(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    doc = SimpleNamespace(id=1)
    _use_db(monkeypatch, _Session(doc=doc))

    async def _ok(**_kw: Any) -> Any:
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

    monkeypatch.setattr("palimpsesto.api.routes.diff.diff", _ok)
    result = runner.invoke(app, ["diff", "D", "--from", "1", "--to", "2", "--verbose"])
    assert result.exit_code == 0

    async def _boom(**_kw: Any) -> Any:
        raise RuntimeError("diff down")

    monkeypatch.setattr("palimpsesto.api.routes.diff.diff", _boom)
    failed = runner.invoke(app, ["diff", "D", "--from", "1", "--to", "2"])
    assert failed.exit_code == 1
    assert "Diff failed" in failed.stdout


# ---------------- contradictions actions ----------------


def test_contradictions_list_failure(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _boom(**_kw: Any) -> Any:
        raise RuntimeError("list down")

    monkeypatch.setattr("palimpsesto.api.routes.contradictions.list_contradictions", _boom)
    result = runner.invoke(app, ["contradictions", "list"])
    assert result.exit_code == 1
    assert "List failed" in result.stdout


def test_contradictions_reject_success(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _fake_update(**_kw: Any) -> None:
        return None

    monkeypatch.setattr("palimpsesto.api.routes.contradictions.update_contradiction", _fake_update)
    result = runner.invoke(app, ["contradictions", "reject", "--id", "3"])
    assert result.exit_code == 0
    assert "rejeitada" in result.stdout


def test_contradictions_update_failure(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _boom(**_kw: Any) -> Any:
        raise RuntimeError("update down")

    monkeypatch.setattr("palimpsesto.api.routes.contradictions.update_contradiction", _boom)
    result = runner.invoke(app, ["contradictions", "confirm", "--id", "3"])
    assert result.exit_code == 1
    assert "Update failed" in result.stdout


# ---------------- health ----------------


def test_health_ollama_not_responding(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, _Session())

    class _Ollama:
        async def health_check(self) -> bool:
            return False

    monkeypatch.setattr("palimpsesto.llm.client.OllamaClient", _Ollama)
    result = runner.invoke(app, ["health"])
    assert result.exit_code == 0
    assert "Ollama: not responding" in result.stdout


def test_health_ollama_error(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, _Session())

    class _Ollama:
        async def health_check(self) -> bool:
            raise RuntimeError("ollama down")

    monkeypatch.setattr("palimpsesto.llm.client.OllamaClient", _Ollama)
    result = runner.invoke(app, ["health"])
    assert result.exit_code == 0
    assert "Ollama: ollama down" in result.stdout


# ---------------- display helpers ----------------


def test_display_ask_no_evidence_and_full(capsys: pytest.CaptureFixture[str]) -> None:
    from types import SimpleNamespace

    from palimpsesto.cli.main import display_ask_response

    display_ask_response(SimpleNamespace(answer="nada", confidence="no_evidence"))
    assert "nada" in capsys.readouterr().out
    display_ask_response(
        SimpleNamespace(
            answer="22 dias.",
            confidence="high",
            as_of="2025-01-01",
            sources=[
                SimpleNamespace(document="D", version=1, section=None, valid_from="2024-01-01")
            ],
            warnings=[SimpleNamespace(message="atenção")],
        )
    )
    out = capsys.readouterr().out
    assert "22 dias." in out
    assert "high" in out
    assert "atenção" in out


def test_display_diff_empty_and_verbose(capsys: pytest.CaptureFixture[str]) -> None:
    from types import SimpleNamespace

    from palimpsesto.cli.main import display_diff_response

    response = SimpleNamespace(
        version_a=SimpleNamespace(version_no=1),
        version_b=SimpleNamespace(version_no=2),
        summary="s",
        changes=[],
    )
    display_diff_response(response, verbose=True)
    assert "No changes" in capsys.readouterr().out
    response.changes = [
        SimpleNamespace(
            section_a="a",
            section_b=None,
            change_type="alterada",
            description="d",
            similarity=None,
            nli_score=None,
            nli_ab=None,
            nli_ba=None,
            nli_available=True,
            nli_status="ok",
            alignment_mode="semantic",
            summary=None,
        )
    ]
    display_diff_response(response, verbose=True)
    out = capsys.readouterr().out
    assert "alterada" in out
    assert "nli_ab" in out


def test_display_contradictions_empty_and_verbose(capsys: pytest.CaptureFixture[str]) -> None:
    from types import SimpleNamespace

    from palimpsesto.cli.main import display_contradictions

    display_contradictions(SimpleNamespace(total=0, contradictions=[]), verbose=True)
    assert "No contradictions" in capsys.readouterr().out
    display_contradictions(
        SimpleNamespace(
            total=1,
            contradictions=[
                SimpleNamespace(
                    id=1,
                    nli_score=0.5,
                    status="pendente",
                    reviewed_by=None,
                    nli_status=None,
                    mode=None,
                    as_of=None,
                    signals=None,
                )
            ],
        ),
        verbose=True,
    )
    out = capsys.readouterr().out
    assert "pendente" in out
    assert "Sinais" in out


# ---------------- data lifecycle commands ----------------


def test_data_export(runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    _use_db(monkeypatch, object())

    async def _export(session: Any, tenant: str, handle: Any) -> dict[str, Any]:
        handle.write("{}")
        return {"tenant": tenant, "rows": 0}

    monkeypatch.setattr("palimpsesto.data_lifecycle.export_tenant", _export)
    out = tmp_path / "export.jsonl"
    result = runner.invoke(app, ["data", "export", "--tenant", "t", "--out", str(out)])
    assert result.exit_code == 0
    assert out.read_text(encoding="utf-8") == "{}"


def test_data_erase_document_and_tenant(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _doc(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"document_id": 1}

    async def _tenant(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"tenant": "t"}

    monkeypatch.setattr("palimpsesto.data_lifecycle.erase_document", _doc)
    monkeypatch.setattr("palimpsesto.data_lifecycle.erase_tenant", _tenant)
    assert (
        runner.invoke(app, ["data", "erase", "--tenant", "t", "--document-id", "1"]).exit_code == 0
    )
    assert runner.invoke(app, ["data", "erase", "--tenant", "t"]).exit_code == 0


def test_data_retention(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _retention(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"removed": 0}

    monkeypatch.setattr("palimpsesto.data_lifecycle.apply_retention", _retention)
    result = runner.invoke(app, ["data", "retention", "--tenant", "t", "--older-than-days", "30"])
    assert result.exit_code == 0


def test_data_command_value_error_exits(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _boom(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise ValueError("confirmation token required")

    monkeypatch.setattr("palimpsesto.data_lifecycle.erase_tenant", _boom)
    result = runner.invoke(app, ["data", "erase", "--tenant", "t"])
    assert result.exit_code == 1
    assert "confirmation token required" in result.stdout


# ---------------- sharepoint sync command ----------------


def test_sync_sharepoint_requires_token(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PALIMPSESTO_GRAPH_TOKEN", raising=False)
    result = runner.invoke(app, ["sync", "sharepoint", "--site-id", "s", "--drive-id", "d"])
    assert result.exit_code == 2
    assert "Falta o token Graph" in result.stdout


def test_sync_sharepoint_runs(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setenv("PALIMPSESTO_GRAPH_TOKEN", "token")
    _use_db(monkeypatch, _Session())

    class _Graph:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        async def __aenter__(self) -> _Graph:
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def get_bytes(self, _url: str) -> bytes:
            return b"x"

    monkeypatch.setattr("palimpsesto.connectors.graph.GraphClient", _Graph)
    monkeypatch.setattr(
        "palimpsesto.connectors.sharepoint.SharePointDeltaSource",
        lambda *_a, **_k: SimpleNamespace(base_url="https://graph"),
    )
    monkeypatch.setattr("palimpsesto.connectors.sharepoint.DbSyncState", lambda *_a, **_k: object())
    monkeypatch.setattr("palimpsesto.ingest.pipeline.IngestionPipeline", lambda *_a, **_k: object())

    async def _sync(*_a: Any, **_k: Any) -> dict[str, int]:
        return {"ingested": 1}

    monkeypatch.setattr("palimpsesto.ingest.sharepoint_sync.sync_sharepoint", _sync)
    result = runner.invoke(app, ["sync", "sharepoint", "--site-id", "s", "--drive-id", "d"])
    assert result.exit_code == 0
    assert "ingested" in result.stdout

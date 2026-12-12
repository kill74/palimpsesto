"""Coverage-targeted tests for CLI, retrieval, temporal and observability edges.

Hermetic: every DB/Graph/Ollama/Redis/OTel-SDK dependency is faked or
injected via ``monkeypatch`` (restored after each test). The fake-module
tests for the optional OTEL SDK / Redis extras install lightweight
stand-ins in ``sys.modules`` so the enabled paths of
``configure_tracing``/``RedisStore`` run without the extras installed
and without polluting the process-global OTEL provider.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from datetime import date, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
import typer
from starlette.requests import Request
from typer.testing import CliRunner

from palimpsesto.api.ratelimit import RateLimitMiddleware, RedisStore
from palimpsesto.api.schemas import AskResponse, WarningResponse
from palimpsesto.cli import main as cli_main
from palimpsesto.cli.main import app, display_diff_response
from palimpsesto.config import settings
from palimpsesto.connectors.graph import GraphError
from palimpsesto.db.models import DocumentVersion, VersionStatus
from palimpsesto.ingest.pipeline import IngestionError
from palimpsesto.log_config import JsonFormatter
from palimpsesto.observability import TracingMiddleware, configure_tracing
from palimpsesto.retrieval.temporal import TemporalRetriever
from palimpsesto.temporal.align import (
    Section,
    SectionMatch,
    _annotate_nm,
    _is_metadata_section,
    _lexical_similarity,
    align_sections_with_meta,
)
from palimpsesto.temporal.analyzer import Change, TemporalAnalyzer
from palimpsesto.temporal.classify import _canonical_number, _entity_tokens, signatures_differ

# ---------------------------------------------------------------------------
# Shared CLI fakes (pattern from tests/test_cli_commands.py)
# ---------------------------------------------------------------------------


class _CM:
    def __init__(self, session: Any, events: list[str] | None = None) -> None:
        self._session = session
        self._events = events

    async def __aenter__(self) -> Any:
        return self._session

    async def __aexit__(self, *_exc: object) -> bool:
        if self._events is not None:
            self._events.append("exit")
        return False


class _FakeDB:
    def __init__(self, session: Any, events: list[str] | None = None) -> None:
        self._session = session
        self._events = events

    def session(self, *_a: Any, **_k: Any) -> _CM:
        return _CM(self._session, self._events)


class _Session:
    async def commit(self) -> None:
        return None


def _use_db(monkeypatch: pytest.MonkeyPatch, session: Any, events: list[str] | None = None) -> None:
    monkeypatch.setattr(cli_main, "db", _FakeDB(session, events))


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


class _FakeGraphClient:
    def __init__(self, token: str | None = None) -> None:
        self.token = token

    async def __aenter__(self) -> _FakeGraphClient:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def get_bytes(self, _url: str) -> bytes:
        return b"x"


def _patch_sync(
    monkeypatch: pytest.MonkeyPatch,
    sync_fn: Any,
    graph_cls: Any = _FakeGraphClient,
) -> None:
    monkeypatch.setenv("PALIMPSESTO_GRAPH_TOKEN", "token")
    _use_db(monkeypatch, _Session())
    monkeypatch.setattr("palimpsesto.connectors.graph.GraphClient", graph_cls)
    monkeypatch.setattr(
        "palimpsesto.connectors.sharepoint.SharePointDeltaSource",
        lambda *_a, **_k: SimpleNamespace(base_url="https://graph.example"),
    )
    monkeypatch.setattr("palimpsesto.connectors.sharepoint.DbSyncState", lambda *_a, **_k: object())
    monkeypatch.setattr("palimpsesto.ingest.pipeline.IngestionPipeline", lambda *_a, **_k: object())
    monkeypatch.setattr("palimpsesto.ingest.sharepoint_sync.sync_sharepoint", sync_fn)


# ---------------------------------------------------------------------------
# CLI: ingest folder failure / ask degraded / ask Exit / diff non-verbose
# ---------------------------------------------------------------------------


def test_ingest_folder_failure_commits_then_exits(
    runner: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Folder ingest records the failure and exits only after the session closes."""
    events: list[str] = []
    _use_db(monkeypatch, object(), events)

    async def _boom(self: Any, **_kw: Any) -> Any:
        raise IngestionError("partial folder failure")

    monkeypatch.setattr("palimpsesto.ingest.pipeline.IngestionPipeline.ingest_folder", _boom)
    result = runner.invoke(
        app,
        ["ingest", str(tmp_path), "--doc", "D", "--valid-from", "2024-01-01"],
    )
    assert result.exit_code == 1
    assert "Ingestion failed: partial folder failure" in result.stdout
    # The deferred exit happens after the session block (so successful
    # files flushed in savepoints are committed, not rolled back).
    assert events == ["exit"]


def _ask_response(**overrides: Any) -> AskResponse:
    base: dict[str, Any] = {
        "answer": "22 dias úteis.",
        "as_of": date(2025, 3, 1),
        "confidence": "high",
        "sources": [],
        "warnings": [],
        "metadata": {"num_results": 0},
    }
    base.update(overrides)
    return AskResponse(**base)


def test_ask_degraded_metadata_error_exits_1(runner: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _fake(**_kw: Any) -> AskResponse:
        return _ask_response(metadata={"error": "internal_error"})

    monkeypatch.setattr("palimpsesto.api.routes.ask.ask", _fake)
    result = runner.invoke(app, ["ask", "quantos dias?"])
    assert result.exit_code == 1
    assert "Ask degraded to internal_error" in result.stdout


def test_ask_degraded_error_warning_exits_1(runner: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_db(monkeypatch, object())

    async def _fake(**_kw: Any) -> AskResponse:
        return _ask_response(
            warnings=[WarningResponse(type="error", message="nli boom internally")]
        )

    monkeypatch.setattr("palimpsesto.api.routes.ask.ask", _fake)
    result = runner.invoke(app, ["ask", "quantos dias?"])
    assert result.exit_code == 1
    assert "Ask degraded to internal_error" in result.stdout


def test_ask_exit_exception_propagates_unchanged(
    runner: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Typer Exit raised downstream stays that code (not flattened to 1)."""
    _use_db(monkeypatch, object())

    async def _exit(**_kw: Any) -> AskResponse:
        raise typer.Exit(3)

    monkeypatch.setattr("palimpsesto.api.routes.ask.ask", _exit)
    result = runner.invoke(app, ["ask", "x"])
    assert result.exit_code == 3
    assert "Ask failed" not in result.stdout


def test_display_diff_nonverbose_skips_signals(capsys: pytest.CaptureFixture[str]) -> None:
    response = SimpleNamespace(
        version_a=SimpleNamespace(version_no=1),
        version_b=SimpleNamespace(version_no=2),
        summary="s",
        changes=[
            SimpleNamespace(
                section_a=None,
                section_b="s",
                change_type="alterada",
                description="mudou",
            )
        ],
    )
    display_diff_response(response, verbose=False)
    out = capsys.readouterr().out
    assert "mudou" in out
    assert "Sinais" not in out


def test_cli_main_module_as_main_shows_help(monkeypatch: pytest.MonkeyPatch) -> None:
    """Executing cli/main.py as __main__ invokes the Typer app (line 846)."""
    monkeypatch.setattr(sys, "argv", ["palimpsesto", "--help"])
    spec = importlib.util.spec_from_file_location("__main__", cli_main.__file__)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with pytest.raises(SystemExit) as exc_info:
        spec.loader.exec_module(module)
    assert exc_info.value.code == 0


# ---------------------------------------------------------------------------
# CLI: data export temp cleanup / sync sharepoint edges
# ---------------------------------------------------------------------------


def test_data_export_failure_unlinks_temp_preserves_previous(
    runner: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_db(monkeypatch, object())
    out = tmp_path / "export.jsonl"
    out.write_text("previous-good\n", encoding="utf-8")

    async def _boom(_session: Any, _tenant: str, handle: Any) -> dict[str, Any]:
        handle.write("partial")
        raise RuntimeError("export boom")

    monkeypatch.setattr("palimpsesto.data_lifecycle.export_tenant", _boom)
    result = runner.invoke(app, ["data", "export", "--tenant", "t", "--out", str(out)])
    assert result.exit_code == 1
    assert isinstance(result.exception, RuntimeError)
    assert out.read_text(encoding="utf-8") == "previous-good\n"
    # The sibling .part temp file was unlinked on failure.
    assert [p.name for p in tmp_path.iterdir()] == ["export.jsonl"]


def test_sync_sharepoint_missing_site_or_drive_exits_2(
    runner: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "PALIMPSESTO_GRAPH_SITE_ID",
        "PALIMPSESTO_GRAPH_DRIVE_ID",
        "PALIMPSESTO_TENANT_ID",
        "PALIMPSESTO_GRAPH_TOKEN",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(settings, "graph_site_id", None)
    monkeypatch.setattr(settings, "graph_drive_id", None)
    result = runner.invoke(app, ["sync", "sharepoint"])
    assert result.exit_code == 2
    assert "Falta site/drive Graph" in result.stdout


def test_sync_sharepoint_fetch_builds_quoted_url(
    runner: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured_urls: list[str] = []
    captured_data: list[bytes] = []

    class _Graph:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        async def __aenter__(self) -> _Graph:
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def get_bytes(self, url: str) -> bytes:
            captured_urls.append(url)
            return b"payload-bytes"

    async def _sync(_src: Any, _state: Any, _pipe: Any, fetch: Any, dry_run: bool = False) -> Any:
        data = await fetch(
            SimpleNamespace(item_id="a/b c"),
            SimpleNamespace(version_id="v/1 2"),
        )
        captured_data.append(data)
        return {"bytes": len(data), "dry_run": dry_run}

    _patch_sync(monkeypatch, _sync, _Graph)
    result = runner.invoke(app, ["sync", "sharepoint", "--site-id", "s", "--drive-id", "d"])
    assert result.exit_code == 0, result.stdout
    assert captured_urls == ["https://graph.example/items/a%2Fb%20c/versions/v%2F1%202/content"]
    assert captured_data == [b"payload-bytes"]


def test_sync_sharepoint_graph_and_ingestion_errors_exit_1(
    runner: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _graph_boom(*_a: Any, **_k: Any) -> Any:
        raise GraphError("graph down")

    _patch_sync(monkeypatch, _graph_boom)
    result = runner.invoke(app, ["sync", "sharepoint", "--site-id", "s", "--drive-id", "d"])
    assert result.exit_code == 1
    assert "SharePoint sync failed: graph down" in result.stdout

    async def _ingest_boom(*_a: Any, **_k: Any) -> Any:
        raise IngestionError("ingest down")

    monkeypatch.setattr("palimpsesto.ingest.sharepoint_sync.sync_sharepoint", _ingest_boom)
    result = runner.invoke(app, ["sync", "sharepoint", "--site-id", "s", "--drive-id", "d"])
    assert result.exit_code == 1
    assert "SharePoint sync failed: ingest down" in result.stdout


# ---------------------------------------------------------------------------
# Retrieval: constructor/search validation, belief params, embedding degrade
# ---------------------------------------------------------------------------


def _retriever(session: Any = None, **kwargs: Any) -> TemporalRetriever:
    if session is None:
        session = AsyncMock()
        session.info = {}
    return TemporalRetriever(session=session, **kwargs)


@pytest.mark.parametrize("bad_top_k", [-1, 1.5, True, "10"])
def test_retriever_constructor_rejects_bad_top_k(bad_top_k: Any) -> None:
    with pytest.raises(ValueError, match="top_k"):
        TemporalRetriever(session=MagicMock(), top_k=bad_top_k)


@pytest.mark.parametrize("bad_min_score", [float("inf"), float("nan")])
def test_retriever_constructor_rejects_nonfinite_min_score(bad_min_score: float) -> None:
    with pytest.raises(ValueError, match="min_score"):
        TemporalRetriever(session=MagicMock(), min_score=bad_min_score)


@pytest.mark.asyncio
async def test_search_rejects_bad_knobs_before_body() -> None:
    retriever = _retriever()
    with pytest.raises(ValueError, match="hybrid_alpha"):
        await retriever.search("q", hybrid_alpha=1.5)
    with pytest.raises(ValueError, match="top_k"):
        await retriever.search("q", top_k=-1)
    with pytest.raises(ValueError, match="top_k"):
        await retriever.search("q", top_k=1.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="min_score"):
        await retriever.search("q", min_score=float("inf"))


def test_belief_params_rejects_naive_known_at() -> None:
    retriever = _retriever()
    with pytest.raises(ValueError, match="timezone-aware"):
        retriever._belief_params(date(2025, 1, 1), datetime(2025, 1, 1))  # noqa: DTZ001


def _ollama_class(vec: Any = None, exc: Exception | None = None) -> Any:
    class _FakeOllama:
        async def embed(self, _text: str) -> Any:
            if exc is not None:
                raise exc
            return vec

    return _FakeOllama


@pytest.mark.asyncio
async def test_get_embedding_empty_vector_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("palimpsesto.llm.client.OllamaClient", _ollama_class(vec=[]))
    retriever = _retriever(embedding_dim=2)
    assert await retriever._get_embedding("q") is None


@pytest.mark.asyncio
async def test_get_embedding_wrong_dimension_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("palimpsesto.llm.client.OllamaClient", _ollama_class(vec=[0.1, 0.2]))
    retriever = _retriever(embedding_dim=3)
    assert await retriever._get_embedding("q") is None


@pytest.mark.asyncio
async def test_get_embedding_nonfinite_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    retriever = _retriever(embedding_dim=2)
    for vec in ([float("nan"), 0.0], [float("inf"), 0.0], [True, 0.0]):
        monkeypatch.setattr("palimpsesto.llm.client.OllamaClient", _ollama_class(vec=vec))
        assert await retriever._get_embedding("q") is None


def _session_with_rows(rows: list[tuple[Any, ...]]) -> AsyncMock:
    session = AsyncMock()
    session.info = {}
    result = MagicMock()
    result.fetchall.return_value = rows
    session.execute.return_value = result
    return session


def _row(chunk_id: int, score: Any) -> tuple[Any, ...]:
    return (chunk_id, 1, "S", chunk_id, 1, "texto", score, "native", None)


@pytest.mark.asyncio
async def test_vector_search_below_min_row_then_above() -> None:
    """A below-floor row must not abort the loop (762->760 branch)."""
    session = _session_with_rows([_row(1, 0.1), _row(2, 0.9)])
    retriever = _retriever(session)
    retriever._get_embedding = AsyncMock(return_value=[0.1])  # type: ignore[method-assign]
    results = await retriever._vector_search("q", top_k=5, min_score=0.5)
    assert [r["chunk_id"] for r in results] == [2]
    assert results[0]["type"] == "vector"


@pytest.mark.asyncio
async def test_hybrid_search_null_and_below_min_rows_skipped() -> None:
    """NULL score skips; below-floor row continues the loop (860->856)."""
    session = _session_with_rows([_row(1, None), _row(2, 0.1), _row(3, 0.9)])
    retriever = _retriever(session)
    retriever._get_embedding = AsyncMock(return_value=[0.1])  # type: ignore[method-assign]
    results = await retriever._hybrid_search("q", top_k=5, min_score=0.5, alpha=0.5)
    assert [r["chunk_id"] for r in results] == [3]
    assert results[0]["type"] == "hybrid"


# ---------------------------------------------------------------------------
# Temporal analyzer remaining lines
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_chunk_texts_by_version_empty_short_circuits() -> None:
    session = AsyncMock()
    analyzer = TemporalAnalyzer(session=session)
    assert await analyzer._get_chunk_texts_by_version([]) == {}
    session.execute.assert_not_awaited()


def test_generate_summary_uncounted_changes_report_no_changes() -> None:
    analyzer = TemporalAnalyzer(session=AsyncMock())
    version_a = DocumentVersion(
        id=1, document_id=1, version_no=1, content_hash="a", valid_from=date(2023, 1, 1)
    )
    version_b = DocumentVersion(
        id=2, document_id=1, version_no=2, content_hash="b", valid_from=date(2024, 1, 1)
    )
    summary = analyzer._generate_summary([Change("inalterada")], version_a, version_b)
    assert summary == "No changes between v1 and v2"


@pytest.mark.asyncio
async def test_find_supersedes_below_threshold_pair_then_next() -> None:
    """First pair below threshold must continue to the next pair (274->256)."""
    versions = [
        DocumentVersion(
            id=n,
            document_id=1,
            version_no=n,
            content_hash=f"h{n}",
            valid_from=date(2023 + n - 1, 1, 1),
            status=VersionStatus.VIGENTE,
        )
        for n in (1, 2, 3)
    ]
    mock_session = AsyncMock()
    versions_result = MagicMock()
    versions_result.scalars.return_value.all.return_value = versions
    texts_result = MagicMock()
    texts_result.all.return_value = [
        (1, "alpha beta"),
        (2, "gamma delta"),
        (3, "alpha beta gamma"),
    ]
    mock_session.execute.side_effect = [versions_result, texts_result]
    candidates = await TemporalAnalyzer(session=mock_session).find_supersedes_candidates(
        document_id=1, min_similarity=0.4
    )
    # 1-2 similarity 0 (below), 1-3 = 2/3 (candidate), 2-3 = 1/4 (below).
    assert [(c["supersedes_id"], c["superseded_by_id"]) for c in candidates] == [(1, 3)]


# ---------------------------------------------------------------------------
# Temporal classify remaining branches
# ---------------------------------------------------------------------------


def test_canonical_number_en_thousands_and_invalid() -> None:
    assert _canonical_number("1,000") == "1000"
    assert _canonical_number("1,234.50") == "1234.5"
    # String fast paths (equivalent to Decimal normalize formatting).
    assert _canonical_number("007") == "7"
    assert _canonical_number("-007") == "-7"
    assert _canonical_number("-0") == "-0"
    assert _canonical_number("100.0") == "100"
    assert _canonical_number("-0.5") == "-0.5"
    assert _canonical_number("00.50") == "0.5"
    assert _canonical_number(".5") == "0.5"
    # InvalidOperation fallback: non-numeric token returned unchanged.
    assert _canonical_number("abc") == "abc"
    assert not signatures_differ("valor 1,000 euros", "valor 1000 euros")
    assert signatures_differ("valor 1,000 euros", "valor 2000 euros")


def test_entity_tokens_skip_stopword_capital() -> None:
    tokens = _entity_tokens("segundo João Artigo Assina o documento")
    assert "João" in tokens
    assert "Assina" in tokens
    # "Artigo" is a capitalized stopword: skipped, loop continues (476->469).
    assert "Artigo" not in tokens
    assert "artigo" not in tokens


# ---------------------------------------------------------------------------
# Temporal align remaining branches
# ---------------------------------------------------------------------------


def _sec(
    title: str | None,
    text: str,
    index: int,
    embedding: Any = None,
) -> Section:
    return Section(title=title, text=text, index=index, embedding=embedding)


def test_lexical_similarity_nonempty_pair() -> None:
    assert _lexical_similarity("a b c", "b c d") == pytest.approx(0.5)


def test_is_metadata_empty_body_without_pattern_match() -> None:
    # Body empty -> per-pattern scan runs and finds nothing (235->238).
    assert _is_metadata_section("Artigo 1", "", None) is False


def test_annotate_nm_added_removed_not_contained_in_any_container() -> None:
    aligned_a = _sec("A", "conteudo alinhado original suficientemente longo", 0)
    aligned_b = _sec("A", "conteudo alinhado original suficientemente longo", 0)
    aligned = SectionMatch(aligned_a, aligned_b, 0.9, "aligned")
    added = SectionMatch(
        None,
        _sec("Novo", "texto adicionado totalmente diferente do alinhado", 1),
        None,
        "added",
    )
    removed = SectionMatch(
        _sec("Velho", "texto removido totalmente diferente do alinhado", 2),
        None,
        None,
        "removed",
    )
    out = _annotate_nm([aligned, added, removed])
    # Both scans exhausted every container without a containment hit.
    assert added.match_kind == "aligned"
    assert removed.match_kind == "aligned"
    assert added.group_id is None and removed.group_id is None
    assert out[0] is aligned


def test_align_jaccard_empty_side_with_embeddings_elsewhere() -> None:
    """One side token-empty: inner _jaccard returns 0.0 (line 534)."""
    old = [_sec("A", "", 0, [1.0, 0.0])]
    new = [_sec("A", "palavras novas aqui", 0, None)]
    result = align_sections_with_meta(old, new)
    aligned = [m for m in result.matches if m.status == "aligned"]
    assert result.method == "embedding"
    assert aligned and aligned[0].similarity == 0.0


def test_align_embedding_matrix_build_failure_falls_back_to_lexical() -> None:
    """A non-numeric embedding breaks matrix build; per-pair lexical still pairs."""
    old = [_sec("A", "mesmo texto aqui", 0, ["bad", 1.0])]
    new = [_sec("A", "mesmo texto aqui", 0, None)]
    result = align_sections_with_meta(old, new)
    assert result.method == "embedding"
    aligned = [m for m in result.matches if m.status == "aligned"]
    assert aligned and aligned[0].similarity == 1.0


def test_align_mixed_dimension_embeddings_use_per_pair_cosine_and_reject() -> None:
    """Mixed dims -> no matrix; per-pair cosine is None (line 606) -> rejected."""
    old = [_sec("A", "texto igual", 0, [1.0, 0.0])]
    new = [_sec("A", "texto igual", 0, [1.0, 0.0, 0.0])]
    result = align_sections_with_meta(old, new)
    assert result.method == "embedding"
    assert not any(m.status == "aligned" for m in result.matches)
    assert {m.status for m in result.matches} == {"added", "removed"}


def test_align_zero_norm_embedding_rejected() -> None:
    """Zero-norm vector: matrix row stays zero (572->567), pair unscorable."""
    old = [_sec("A", "texto igual", 0, [0.0, 0.0])]
    new = [_sec("A", "texto igual", 0, [1.0, 0.0])]
    result = align_sections_with_meta(old, new)
    assert not any(m.status == "aligned" for m in result.matches)


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_align_nonfinite_embedding_matrix_fallback_rejects() -> None:
    """Non-finite candidate matrix (581->591): per-pair cosine also None."""
    old = [_sec("A", "texto igual", 0, [float("inf"), 0.0])]
    new = [_sec("A", "texto igual", 0, [1.0, 0.0])]
    result = align_sections_with_meta(old, new)
    assert not any(m.status == "aligned" for m in result.matches)
    assert {m.status for m in result.matches} == {"added", "removed"}


# ---------------------------------------------------------------------------
# log_config: non-serializable extras
# ---------------------------------------------------------------------------


def _log_record() -> Any:
    return logging.LogRecord(
        name="palimpsesto.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello %s",
        args=("mundo",),
        exc_info=None,
    )


def test_json_formatter_non_serializable_extra_falls_back_to_repr() -> None:
    record = _log_record()
    bad_set = {1, 2}
    record.bad_value = bad_set
    circular: list[Any] = []
    circular.append(circular)
    record.circular = circular
    import json as _json

    payload = _json.loads(JsonFormatter().format(record))
    assert payload["bad_value"] == repr(bad_set)
    assert payload["circular"] == repr(circular)


# ---------------------------------------------------------------------------
# Observability: configure_tracing with fake SDK modules; middleware scopes
# ---------------------------------------------------------------------------


class _FakeResource:
    @staticmethod
    def create(attrs: Any) -> dict[str, Any]:
        return {"attrs": dict(attrs)}


class _FakeProvider:
    def __init__(self, resource: Any = None) -> None:
        self.resource = resource
        self.processors: list[Any] = []

    def add_span_processor(self, processor: Any) -> None:
        self.processors.append(processor)


class _FakeBatchProcessor:
    def __init__(self, exporter: Any) -> None:
        self.exporter = exporter


class _FakeExporter:
    def __init__(self, endpoint: str | None = None) -> None:
        self.endpoint = endpoint


def _fake_sdk_modules() -> dict[str, ModuleType]:
    sdk = ModuleType("opentelemetry.sdk")
    resources = ModuleType("opentelemetry.sdk.resources")
    resources.Resource = _FakeResource  # type: ignore[attr-defined]
    trace_mod = ModuleType("opentelemetry.sdk.trace")
    trace_mod.TracerProvider = _FakeProvider  # type: ignore[attr-defined]
    export_mod = ModuleType("opentelemetry.sdk.trace.export")
    export_mod.BatchSpanProcessor = _FakeBatchProcessor  # type: ignore[attr-defined]
    sdk.resources = resources  # type: ignore[attr-defined]
    sdk.trace = trace_mod  # type: ignore[attr-defined]
    trace_mod.export = export_mod  # type: ignore[attr-defined]
    return {
        "opentelemetry.sdk": sdk,
        "opentelemetry.sdk.resources": resources,
        "opentelemetry.sdk.trace": trace_mod,
        "opentelemetry.sdk.trace.export": export_mod,
    }


def _fake_exporter_modules() -> dict[str, ModuleType]:
    names = [
        "opentelemetry.exporter",
        "opentelemetry.exporter.otlp",
        "opentelemetry.exporter.otlp.proto",
        "opentelemetry.exporter.otlp.proto.http",
        "opentelemetry.exporter.otlp.proto.http.trace_exporter",
    ]
    modules = {name: ModuleType(name) for name in names}
    modules[names[-1]].OTLPSpanExporter = _FakeExporter  # type: ignore[attr-defined]
    return modules


def _install_modules(monkeypatch: pytest.MonkeyPatch, modules: dict[str, Any]) -> None:
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)


def test_configure_tracing_fake_sdk_no_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_modules(monkeypatch, _fake_sdk_modules())
    monkeypatch.setattr(settings, "otel_exporter_endpoint", None)
    captured: list[Any] = []
    from palimpsesto import observability

    monkeypatch.setattr(observability.trace, "set_tracer_provider", captured.append)
    assert configure_tracing(force=True) is True
    assert len(captured) == 1
    assert captured[0].processors == []
    assert captured[0].resource == {"attrs": {"service.name": settings.otel_service_name}}


def test_configure_tracing_fake_sdk_with_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_modules(monkeypatch, _fake_sdk_modules())
    _install_modules(monkeypatch, _fake_exporter_modules())
    monkeypatch.setattr(settings, "otel_exporter_endpoint", "http://collector:4318/v1/traces")
    captured: list[Any] = []
    from palimpsesto import observability

    monkeypatch.setattr(observability.trace, "set_tracer_provider", captured.append)
    assert configure_tracing(force=True) is True
    assert len(captured) == 1
    assert len(captured[0].processors) == 1
    assert captured[0].processors[0].exporter.endpoint == "http://collector:4318/v1/traces"


def test_configure_tracing_endpoint_but_missing_exporter_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_modules(monkeypatch, _fake_sdk_modules())
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http.trace_exporter", None)
    monkeypatch.setattr(settings, "otel_exporter_endpoint", "http://collector:4318/v1/traces")
    captured: list[Any] = []
    from palimpsesto import observability

    monkeypatch.setattr(observability.trace, "set_tracer_provider", captured.append)
    assert configure_tracing(force=True) is False
    assert captured == []


def test_configure_tracing_missing_sdk_returns_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.resources", None)
    monkeypatch.setattr(settings, "otel_exporter_endpoint", None)
    assert configure_tracing(force=True) is False


async def _ok_app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 201, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


async def _receive() -> dict[str, Any]:
    return {"type": "http.request"}


@pytest.mark.asyncio
async def test_tracing_middleware_without_route_template() -> None:
    sent: list[dict[str, Any]] = []

    async def _send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope: dict[str, Any] = {"type": "http", "method": "GET", "path": "/items/42"}
    await TracingMiddleware(_ok_app)(scope, _receive, _send)
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[0]["status"] == 201


@pytest.mark.asyncio
async def test_tracing_middleware_with_route_template() -> None:
    sent: list[dict[str, Any]] = []

    async def _send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/items/42",
        "route": SimpleNamespace(path="/items/{item_id}"),
    }
    await TracingMiddleware(_ok_app)(scope, _receive, _send)
    assert sent and sent[0]["status"] == 201


@pytest.mark.asyncio
async def test_tracing_middleware_app_error_propagates() -> None:
    async def _boom_app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        raise RuntimeError("app boom")

    async def _send(message: dict[str, Any]) -> None:
        return None

    scope: dict[str, Any] = {"type": "http", "method": "GET", "path": "/ping"}
    with pytest.raises(RuntimeError, match="app boom"):
        await TracingMiddleware(_boom_app)(scope, _receive, _send)


# ---------------------------------------------------------------------------
# Rate limit: RedisStore with fake redis module/client; middleware 401 record
# ---------------------------------------------------------------------------


class _FakeRedisClient:
    def __init__(
        self,
        eval_results: list[list[Any]] | None = None,
        keys: list[str] | None = None,
    ) -> None:
        self._eval_results = list(eval_results or [[1, 0]])
        self._keys = list(keys or [])
        self.evals: list[tuple[Any, ...]] = []
        self.deleted: list[str] = []
        self.scan_match: str | None = None

    async def eval(self, script: Any, numkeys: Any, key: Any, *args: Any) -> list[Any]:
        self.evals.append((script, numkeys, key, args))
        if len(self._eval_results) > 1:
            return self._eval_results.pop(0)
        return self._eval_results[0]

    async def scan_iter(self, match: str | None = None) -> Any:
        self.scan_match = match
        for key in self._keys:
            yield key

    async def delete(self, *keys: str) -> int:
        self.deleted.extend(keys)
        return len(keys)


def _fake_redis_modules(client: _FakeRedisClient) -> tuple[dict[str, ModuleType], list[Any]]:
    pkg = ModuleType("redis")
    asyncio_mod = ModuleType("redis.asyncio")
    calls: list[Any] = []

    def _from_url(url: str, **kwargs: Any) -> _FakeRedisClient:
        calls.append((url, kwargs))
        return client

    asyncio_mod.from_url = _from_url  # type: ignore[attr-defined]
    pkg.asyncio = asyncio_mod  # type: ignore[attr-defined]
    return {"redis": pkg, "redis.asyncio": asyncio_mod}, calls


@pytest.mark.asyncio
async def test_redis_store_creates_client_on_first_check(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _FakeRedisClient(eval_results=[[1, 0]])
    modules, calls = _fake_redis_modules(client)
    _install_modules(monkeypatch, modules)
    store = RedisStore(
        url="redis://cache:6379/0",
        max_requests=2,
        window_seconds=60,
        key_prefix="p:rl",
    )
    assert await store.check("1.2.3.4") == (True, 0)
    assert calls == [
        (
            "redis://cache:6379/0",
            {
                "decode_responses": True,
                "socket_connect_timeout": 1.0,
                "socket_timeout": 1.0,
            },
        )
    ]
    assert client.evals and client.evals[0][2] == "p:rl:1.2.3.4"
    # Second use reuses the cached client (365->381 branch).
    assert store._client_or_raise() is client
    assert len(calls) == 1


def test_redis_store_missing_package_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "redis", None)
    monkeypatch.setitem(sys.modules, "redis.asyncio", None)
    store = RedisStore(url="redis://cache:6379/0", max_requests=2, window_seconds=60)
    with pytest.raises(RuntimeError, match="redis package required"):
        store._client_or_raise()


@pytest.mark.asyncio
async def test_redis_store_peek_and_reset_with_preset_client() -> None:
    client = _FakeRedisClient(eval_results=[[0, 9]], keys=["p:rl:a", "p:rl:b"])
    store = RedisStore(
        url="redis://cache:6379/0",
        max_requests=2,
        window_seconds=60,
        key_prefix="p:rl",
    )
    store._client = client
    assert await store.peek("1.2.3.4") == (False, 9)
    assert client.evals and client.evals[0][2] == "p:rl:1.2.3.4"
    await store.reset()
    assert client.scan_match == "p:rl:*"
    assert client.deleted == ["p:rl:a", "p:rl:b"]


@pytest.mark.asyncio
async def test_redis_store_reset_without_keys_skips_delete() -> None:
    client = _FakeRedisClient(keys=[])
    store = RedisStore(url="redis://cache:6379/0", max_requests=2, window_seconds=60)
    store._client = client
    await store.reset()
    assert client.scan_match == "palimpsesto:ratelimit:*"
    assert client.deleted == []


class _FakeStore:
    def __init__(
        self,
        *,
        peek_result: tuple[bool, int] = (True, 0),
        check_result: tuple[bool, int] = (True, 0),
        check_exc: Exception | None = None,
    ) -> None:
        self._peek_result = peek_result
        self._check_result = check_result
        self._check_exc = check_exc
        self.peek_calls = 0
        self.check_calls = 0
        self.keys: list[str] = []

    async def peek(self, _key: str) -> tuple[bool, int]:
        self.peek_calls += 1
        return self._peek_result

    async def check(self, _key: str) -> tuple[bool, int]:
        self.check_calls += 1
        self.keys.append(_key)
        if self._check_exc is not None:
            raise self._check_exc
        return self._check_result

    async def reset(self) -> None:
        return None


def _scope(
    authenticated: bool = True,
    *,
    client: Any = ("1.2.3.4", 1234),
    headers: list[tuple[bytes, bytes]] | None = None,
) -> dict[str, Any]:
    """ATSI scope dict for driving the pure-ASGI middleware directly."""
    if headers is None:
        headers = [(b"authorization", b"Bearer x")] if authenticated else []
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/ping",
        "headers": headers,
    }
    if client is not None:
        scope["client"] = client
    return scope


async def _drive(middleware: Any, scope: dict[str, Any]) -> list[dict[str, Any]]:
    """Run one ASGI exchange through the middleware; return sent messages."""
    sent: list[dict[str, Any]] = []

    async def _send(message: dict[str, Any]) -> None:
        sent.append(message)

    await middleware(scope, _receive, _send)
    return sent


def _status(sent: list[dict[str, Any]]) -> int:
    return int(sent[0]["status"])


def _retry_after(sent: list[dict[str, Any]]) -> str:
    return dict(sent[0]["headers"])[b"retry-after"].decode("latin-1")


def _request(path: str = "/ping", authenticated: bool = True) -> Request:
    headers = [(b"authorization", b"Bearer x")] if authenticated else []
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": headers,
            "client": ("1.2.3.4", 1234),
        }
    )


@pytest.mark.asyncio
async def test_ratelimit_auth_peek_exhausted_rejects_before_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    calls: list[Any] = []

    async def _downstream(scope: Any, _receive: Any, _send: Any) -> None:
        calls.append(scope)

    middleware = RateLimitMiddleware(_downstream)  # type: ignore[arg-type]
    middleware._auth = _FakeStore(peek_result=(False, 5))  # type: ignore[assignment]
    middleware._general = _FakeStore()  # type: ignore[assignment]
    sent = await _drive(middleware, _scope())
    assert _status(sent) == 429
    assert _retry_after(sent) == "5"
    assert calls == []
    assert middleware._auth.check_calls == 0  # type: ignore[attr-defined]


async def test_ratelimit_unauthenticated_skips_auth_peek(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unauthenticated requests draw from the auth tier directly.

    The peek pre-check is skipped (check returns the same verdict);
    an exhausted auth budget still 429s with the check's retry-after.
    """
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    middleware = RateLimitMiddleware(_ok_app)  # type: ignore[arg-type]
    auth = _FakeStore(peek_result=(False, 5), check_result=(False, 7))
    middleware._auth = auth  # type: ignore[assignment]
    middleware._general = _FakeStore()  # type: ignore[assignment]
    sent = await _drive(middleware, _scope(authenticated=False))
    assert _status(sent) == 429
    assert _retry_after(sent) == "7"
    assert auth.peek_calls == 0
    assert auth.check_calls == 1


async def test_ratelimit_store_without_peek_skips_precheck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stores predating `peek` (no attribute) skip straight to check."""
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    middleware = RateLimitMiddleware(_ok_app)  # type: ignore[arg-type]
    middleware._auth = SimpleNamespace(  # type: ignore[assignment]
        check=AsyncMock(return_value=(True, 0)), reset=AsyncMock()
    )
    middleware._general = _FakeStore()  # type: ignore[assignment]
    sent = await _drive(middleware, _scope())
    assert _status(sent) == 201


async def test_ratelimit_401_auth_record_failure_fails_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """401 on the general tier records against the auth budget.

    A broken auth store must fail open and still return the 401
    response unchanged.
    """

    async def _unauthorized_app(_scope: Any, _receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 401, "headers": []})
        await send({"type": "http.response.body", "body": b"unauthorized"})

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    middleware = RateLimitMiddleware(_unauthorized_app)  # type: ignore[arg-type]
    auth = _FakeStore(check_exc=RuntimeError("auth store down"))
    general = _FakeStore(check_result=(True, 0))
    middleware._auth = auth  # type: ignore[assignment]
    middleware._general = general  # type: ignore[assignment]
    sent = await _drive(middleware, _scope())
    assert _status(sent) == 401
    assert general.check_calls == 1
    assert auth.check_calls == 1


@pytest.mark.asyncio
async def test_ratelimit_non_http_scope_passes_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lifespan/websocket scopes are forwarded untouched and uncounted."""
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    middleware = RateLimitMiddleware(_ok_app)  # type: ignore[arg-type]
    auth = _FakeStore(check_result=(False, 9))
    middleware._auth = auth  # type: ignore[assignment]
    middleware._general = _FakeStore(check_result=(False, 9))  # type: ignore[assignment]
    sent = await _drive(middleware, {"type": "lifespan"})
    assert _status(sent) == 201
    assert auth.check_calls == 0


@pytest.mark.asyncio
async def test_ratelimit_unknown_client_uses_shared_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    middleware = RateLimitMiddleware(_ok_app)  # type: ignore[arg-type]
    general = _FakeStore(check_result=(True, 0))
    middleware._general = general  # type: ignore[assignment]
    middleware._auth = _FakeStore()  # type: ignore[assignment]
    sent = await _drive(middleware, _scope(client=None))
    assert _status(sent) == 201
    assert general.keys == ["unknown"]


@pytest.mark.asyncio
async def test_ratelimit_empty_authorization_value_is_unauthenticated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A present-but-empty Authorization header draws from the auth tier."""
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    middleware = RateLimitMiddleware(_ok_app)  # type: ignore[arg-type]
    auth = _FakeStore(check_result=(True, 0))
    general = _FakeStore(check_result=(True, 0))
    middleware._auth = auth  # type: ignore[assignment]
    middleware._general = general  # type: ignore[assignment]
    sent = await _drive(middleware, _scope(headers=[(b"authorization", b"")]))
    assert _status(sent) == 201
    assert auth.check_calls == 1
    assert general.check_calls == 0


@pytest.mark.asyncio
async def test_ratelimit_downstream_exception_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Downstream failures (incl. disconnects) are never swallowed."""

    async def _boom_app(_scope: Any, _receive: Any, _send: Any) -> None:
        raise RuntimeError("client disconnected")

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    middleware = RateLimitMiddleware(_boom_app)  # type: ignore[arg-type]
    auth = _FakeStore(check_result=(True, 0))
    middleware._auth = auth  # type: ignore[assignment]
    middleware._general = _FakeStore(check_result=(True, 0))  # type: ignore[assignment]
    with pytest.raises(RuntimeError, match="client disconnected"):
        await _drive(middleware, _scope())
    assert auth.check_calls == 0

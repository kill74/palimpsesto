"""Regression tests for the senior audit fixes (leaks/bugs/perf/security)."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx

from palimpsesto.api import metrics
from palimpsesto.api.ratelimit import RateLimiter
from palimpsesto.config import settings
from palimpsesto.connectors.graph import GraphClient, GraphError
from palimpsesto.db.models import DocumentVersion, VersionStatus
from palimpsesto.ingest.parsing import parse_markdown
from palimpsesto.ingest.pipeline import IngestionPipeline

# ---------------------------------------------------------------- metrics


async def test_metrics_unmatched_path_uses_bounded_label() -> None:
    """Unique 404 paths must not grow metric label cardinality forever."""
    metrics.reset()

    async def _app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        del scope, receive
        await send({"type": "http.response.start", "status": 404})

    async def _receive() -> dict[str, Any]:
        return {"type": "http.request"}

    sent: list[dict[str, Any]] = []

    async def _send(message: dict[str, Any]) -> None:
        sent.append(message)

    middleware = metrics.MetricsMiddleware(_app)
    scope = {"type": "http", "method": "GET", "path": "/x-unique-attack-12345"}
    await middleware(scope, _receive, _send)
    rendered = metrics.render()
    assert 'path="unmatched"' in rendered
    assert "x-unique-attack-12345" not in rendered
    metrics.reset()


# ---------------------------------------------------------- circuit breaker


@pytest.mark.asyncio
@respx.mock
async def test_half_open_trial_nonretryable_releases_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 404 trial answer must not wedge the breaker half-open forever."""
    from palimpsesto.llm.client import LLMError, OllamaClient, reset_circuit_breakers

    reset_circuit_breakers()
    monkeypatch.setattr(settings, "ollama_retry_backoff", 0.0)
    monkeypatch.setattr(settings, "ollama_max_retries", 0)
    monkeypatch.setattr(settings, "ollama_circuit_failure_threshold", 1)
    monkeypatch.setattr(settings, "ollama_circuit_reset_seconds", 0.001)
    route = respx.post("http://localhost:11434/api/generate").mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(404, json={"error": "model missing"}),
            httpx.Response(200, json={"response": "ok", "done": True}),
        ]
    )
    client = OllamaClient(base_url="http://localhost:11434", model="m")
    with pytest.raises(LLMError):
        await client.generate("hi")  # 503 -> circuit opens
    await asyncio.sleep(0.01)  # cooldown elapsed -> half-open trial
    with pytest.raises(LLMError) as excinfo:
        await client.generate("hi")  # 404 trial: responded, slot released
    assert "HTTP error" in str(excinfo.value)
    # Not wedged: the next call is allowed through as a fresh trial.
    response = await client.generate("hi")
    assert response.text == "ok"
    assert route.call_count == 3
    reset_circuit_breakers()


# ------------------------------------------------------------ rate limiter


def test_rate_limiter_evicts_idle_keys() -> None:
    """Idle keys are swept once enough distinct keys accumulate."""
    limiter = RateLimiter(max_requests=10, window_seconds=60)
    for i in range(1100):
        assert limiter.check(f"key-{i}", now=0.0)
    # Long after the window, the sweep drains incrementally: each check
    # prunes a bounded slice, so repeated checks evict every idle bucket.
    for _ in range(30):
        limiter.check("new-key", now=10_000.0)
    assert len(limiter._hits) <= 2
    assert "key-0" not in limiter._hits


# ------------------------------------------------- future scheduled version


class _SavepointCM:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _pipeline_with_previous(previous: DocumentVersion) -> IngestionPipeline:
    session = AsyncMock()
    session.begin_nested = MagicMock(return_value=_SavepointCM())
    session.flush = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [previous]
    session.execute = AsyncMock(return_value=result)
    return IngestionPipeline(session=session)


async def test_future_version_does_not_close_current_belief() -> None:
    """Ingesting a scheduled version keeps the current version discoverable."""
    previous = DocumentVersion(
        id=1,
        document_id=1,
        version_no=1,
        content_hash="h1",
        valid_from=date(2024, 1, 1),
        valid_to=None,
        status=VersionStatus.VIGENTE,
        known_to=None,
    )
    future = DocumentVersion(
        id=2,
        document_id=1,
        version_no=2,
        content_hash="h2",
        valid_from=date(2030, 1, 1),
        valid_to=None,
        status=VersionStatus.AGENDADA,
    )
    pipeline = _pipeline_with_previous(previous)
    await pipeline._close_previous_version(future)
    assert previous.known_to is None  # current belief NOT ended
    assert previous.status == VersionStatus.VIGENTE  # still the valid version
    assert previous.valid_to == date(2030, 1, 1)  # ranges stay disjoint


async def test_future_version_caps_preset_valid_to() -> None:
    """Preset valid_to beyond a future successor is capped (disjoint ranges).

    Without the cap, both current-belief rows would overlap and the partial
    exclusion constraint would reject every retry of this ingest.
    """
    previous = DocumentVersion(
        id=1,
        document_id=1,
        version_no=1,
        content_hash="h1",
        valid_from=date(2024, 1, 1),
        valid_to=date(2035, 1, 1),  # preset end beyond the successor's start
        status=VersionStatus.VIGENTE,
        known_to=None,
    )
    future = DocumentVersion(
        id=2,
        document_id=1,
        version_no=2,
        content_hash="h2",
        valid_from=date(2030, 1, 1),
        valid_to=None,
        status=VersionStatus.AGENDADA,
    )
    pipeline = _pipeline_with_previous(previous)
    await pipeline._close_previous_version(future)
    assert previous.valid_to == date(2030, 1, 1)
    assert previous.known_to is None
    assert previous.status == VersionStatus.VIGENTE


async def test_effective_version_still_closes_previous() -> None:
    """An already-effective version closes known_to/status as before."""
    previous = DocumentVersion(
        id=1,
        document_id=1,
        version_no=1,
        content_hash="h1",
        valid_from=date(2024, 1, 1),
        valid_to=None,
        status=VersionStatus.VIGENTE,
        known_to=None,
    )
    effective = DocumentVersion(
        id=2,
        document_id=1,
        version_no=2,
        content_hash="h2",
        valid_from=date(2024, 6, 1),
        valid_to=None,
        status=VersionStatus.VIGENTE,
    )
    pipeline = _pipeline_with_previous(previous)
    await pipeline._close_previous_version(effective)
    assert previous.known_to is not None
    assert previous.status == VersionStatus.SUBSTITUIDA


# ------------------------------------------------------------- preamble


def test_markdown_preamble_before_first_heading_is_kept(tmp_path: Path) -> None:
    """Text before the first heading must reach sections/chunks, not vanish."""
    doc = tmp_path / "doc.md"
    doc.write_text(
        "Intro paragraph before any heading.\n\n# Clause 1\nBody text follows.\n",
        encoding="utf-8",
    )
    parsed = parse_markdown(doc)
    assert parsed.sections[0].title == ""
    assert "Intro paragraph" in parsed.sections[0].content

    from palimpsesto.ingest.chunking import chunk_document

    chunks = chunk_document(parsed)
    assert any("Intro paragraph" in c.text for c in chunks)


# --------------------------------------------------------- Graph redirect


@pytest.mark.asyncio
@respx.mock
async def test_graph_get_bytes_follows_redirect_without_auth() -> None:
    """Content redirects are followed (https, bounded) with auth stripped."""
    graph_url = "https://graph.microsoft.com/v1.0/sites/s1/drives/d1/items/i1/content"
    respx.get(graph_url).mock(
        return_value=httpx.Response(
            302, headers={"Location": "https://download.example.net/file.bin"}
        )
    )
    download = respx.get("https://download.example.net/file.bin").mock(
        return_value=httpx.Response(200, content=b"payload")
    )
    async with GraphClient("secret-token", backoff=0.0) as client:
        assert await client.get_bytes(graph_url) == b"payload"
    assert "authorization" not in download.calls.last.request.headers


@pytest.mark.asyncio
@respx.mock
async def test_graph_get_json_redirect_is_an_error() -> None:
    """A 3xx is not a successful JSON payload."""
    url = "https://graph.microsoft.com/v1.0/sites/s1/drives/d1/root/delta"
    # JSON body on the 302: old code would have RETURNED this as a successful
    # payload; new code must raise. (A body-less 302 raised GraphError on old
    # code too, via invalid-JSON handling, making the test non-discriminating.)
    respx.get(url).mock(
        return_value=httpx.Response(
            302, json={"value": []}, headers={"Location": "https://graph.microsoft.com/x"}
        )
    )
    async with GraphClient("t", backoff=0.0) as client:
        with pytest.raises(GraphError):
            await client.get_json(url)


# ----------------------------------------------------- snapshot orphaning


async def test_failed_ingest_discards_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A post-snapshot failure must not orphan the copied raw file."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    source = tmp_path / "doc.md"
    source.write_text("# Title\n\nBody.\n", encoding="utf-8")

    session = AsyncMock()
    session.add = MagicMock()
    session.begin_nested = MagicMock(return_value=_SavepointCM())
    session.flush = AsyncMock(side_effect=RuntimeError("db exploded"))
    pipeline = IngestionPipeline(session=session)
    pipeline._get_or_create_document = AsyncMock(  # type: ignore[method-assign]
        return_value=MagicMock(id=7)
    )
    pipeline._find_version_by_hash = AsyncMock(return_value=None)  # type: ignore[method-assign]

    with pytest.raises(Exception, match="Failed to ingest"):
        await pipeline.ingest_document(
            file_path=source,
            title="Doc",
            valid_from=date(2024, 1, 1),
            version_no=1,
        )
    # This attempt's snapshot file is gone (meta/dir cleanup is deliberately
    # not done: unlinking the shared version dir could remove a concurrent
    # winner's snapshot).
    assert not list((tmp_path / "snapshots").rglob("*.md"))


# ------------------------------------------- doc-swarm fix batch (round 2)


async def test_retention_excludes_document_with_open_ended_version(
    tmp_path: Path,
) -> None:
    """A live (valid_to IS NULL) version must never make a document retirable.

    Regression: ``MAX(valid_to)`` ignores NULLs, so a document with an
    expired old version plus a current open-ended version was proposed
    for deletion. The HAVING clause requires every version closed.
    """
    from sqlalchemy import insert
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from palimpsesto.data_lifecycle import retention_candidates
    from palimpsesto.db.models import Base

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ret.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        documents = Base.metadata.tables["documents"]
        versions = Base.metadata.tables["document_versions"]
        async with AsyncSession(engine) as session:
            mixed_id = (
                await session.execute(insert(documents).values(title="Mixed", tenant_id="t"))
            ).inserted_primary_key[0]
            expired_id = (
                await session.execute(insert(documents).values(title="Expired", tenant_id="t"))
            ).inserted_primary_key[0]
            await session.execute(
                insert(versions).values(
                    document_id=mixed_id,
                    tenant_id="t",
                    version_no=1,
                    content_hash="a" * 64,
                    valid_from=date(2019, 1, 1),
                    valid_to=date(2020, 1, 1),
                    status="substituida",
                )
            )
            await session.execute(
                insert(versions).values(
                    document_id=mixed_id,
                    tenant_id="t",
                    version_no=2,
                    content_hash="b" * 64,
                    valid_from=date(2020, 1, 1),
                    valid_to=None,
                    status="vigente",
                )
            )
            await session.execute(
                insert(versions).values(
                    document_id=expired_id,
                    tenant_id="t",
                    version_no=1,
                    content_hash="c" * 64,
                    valid_from=date(2018, 1, 1),
                    valid_to=date(2019, 1, 1),
                    status="substituida",
                )
            )
            await session.commit()
            candidates = await retention_candidates(session, "t", older_than_days=30)
    finally:
        await engine.dispose()
    candidate_ids = {c["document_id"] for c in candidates}
    assert int(mixed_id) not in candidate_ids  # live open-ended version
    assert int(expired_id) in candidate_ids  # fully expired: still proposed


async def test_unavailable_nli_result_is_not_cached() -> None:
    """A transient outage (unavailable) must not stick in the pair cache."""
    from palimpsesto.llm.nli import OK, UNAVAILABLE, NLIResult, OllamaNLIClassifier

    clf = OllamaNLIClassifier()
    calls = 0

    async def _flaky(premise: str, hypothesis: str) -> NLIResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            return NLIResult(label="neutral", score=0.0, nli_status=UNAVAILABLE)
        return NLIResult(label="entailment", score=0.9, nli_status=OK)

    clf._classify_pair = _flaky  # type: ignore[method-assign]
    first = await clf.predict("a", "b")
    assert first.nli_status == UNAVAILABLE
    second = await clf.predict("a", "b")
    assert second.nli_status == OK
    assert calls == 2


def test_unknown_nli_backend_fails_fast() -> None:
    """A typo'd backend must not silently load the heavy transformers model."""
    from palimpsesto.llm.nli import build_nli_classifier

    with pytest.raises(ValueError, match="unknown NLI backend"):
        build_nli_classifier("transformrs")


def test_list_snapshots_skips_non_numeric_dirs(tmp_path: Path) -> None:
    """A stray ``v``-prefixed directory must not crash snapshot listing."""
    from palimpsesto.ingest.snapshot import Snapshot

    snap = Snapshot(data_dir=tmp_path)
    (snap.snapshots_dir / "default" / "1" / "vendor").mkdir(parents=True)
    assert snap.list_snapshots(1) == []


# ------------------------------------- final-sweep fix batch (round 4)


async def test_effective_successor_caps_preset_predecessor() -> None:
    """Effective successor caps a preset valid_to AND closes belief/status.

    Regression: known_to was mutated before the preset check, so the cap
    was skipped and overlapping ranges survived into candidate generation.
    """
    previous = DocumentVersion(
        id=1,
        document_id=1,
        version_no=1,
        content_hash="h1",
        valid_from=date(2024, 1, 1),
        valid_to=date(2025, 1, 1),
        status=VersionStatus.VIGENTE,
        known_to=None,
    )
    successor = DocumentVersion(
        id=2,
        document_id=1,
        version_no=2,
        content_hash="h2",
        valid_from=date(2024, 6, 1),
        valid_to=None,
        status=VersionStatus.VIGENTE,
    )
    pipeline = _pipeline_with_previous(previous)
    await pipeline._close_previous_version(successor)
    assert previous.valid_to == date(2024, 6, 1)
    assert previous.known_to is not None
    assert previous.status == VersionStatus.SUBSTITUIDA
    assert successor.supersedes_id == 1


async def test_hybrid_search_skips_null_scores() -> None:
    """A NULL blended score (unembedded BM25 hit) must not crash search."""
    from palimpsesto.retrieval.temporal import TemporalRetriever

    session = AsyncMock()
    rows = [
        (1, 1, "s", 0, 1, "unembedded hit", None, "native", None),
        (2, 2, "s", 1, 1, "scored hit", 0.9, "native", None),
    ]
    result = MagicMock()
    result.fetchall.return_value = rows
    session.execute = AsyncMock(return_value=result)
    retriever = TemporalRetriever(session=session)
    retriever._get_embedding = AsyncMock(return_value=[0.1] * 1024)  # type: ignore[method-assign]
    results = await retriever._hybrid_search("query", top_k=10, min_score=0.3, alpha=0.5)
    assert [r["chunk_id"] for r in results] == [2]


async def test_ingest_folder_savepoint_per_file(tmp_path: Path) -> None:
    """One file's failure must not poison the session for the next file."""
    from palimpsesto.ingest.pipeline import IngestionError

    (tmp_path / "a.md").write_text("# A\n\nbody\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("# B\n\nbody\n", encoding="utf-8")
    session = AsyncMock()
    begin_calls: list[int] = []
    session.begin_nested = MagicMock(side_effect=lambda: begin_calls.append(1) or _SavepointCM())
    pipeline = IngestionPipeline(session=session)
    ok_version = MagicMock()
    pipeline.ingest_document = AsyncMock(  # type: ignore[method-assign]
        side_effect=[IngestionError("boom"), ok_version]
    )
    # All files are attempted; the failure surfaces as IngestionError
    # (with the success count) instead of a silently short result list.
    with pytest.raises(IngestionError, match="1 of 2 file\\(s\\) failed"):
        await pipeline.ingest_folder(tmp_path, "Doc", date(2024, 1, 1))
    assert len(begin_calls) == 2  # one savepoint per file


def test_detection_abstains_without_similarity() -> None:
    """Unknown similarity (None) must not pass the numeric-conflict gate."""
    from palimpsesto.contradictions.detection import rule_numeric_conflict

    assert rule_numeric_conflict("Salary is 1000 euros", "Fine is 2000 euros", None) is False
    assert rule_numeric_conflict("Salary is 1000 euros", "Fine is 2000 euros", 0.9) is True


def test_signatures_differ_nfc_nfd_equivalent() -> None:
    """Visually identical NFC/NFD texts must not force a meaning change."""
    import unicodedata

    from palimpsesto.temporal.classify import signatures_differ

    text = "Não pode faltar 22 dias."
    assert signatures_differ(text, unicodedata.normalize("NFD", text)) is False


def test_summary_grounding_no_substring_fallback() -> None:
    """'2' inside '22' must not ground a hallucinated number."""
    from palimpsesto.temporal.summarize import verify_summary_grounded

    assert (
        verify_summary_grounded("Passa de 2 dias", "Tem 22 dias de férias", "Tem 30 dias") is False
    )
    assert (
        verify_summary_grounded("Tem 22 dias de férias", "Tem 22 dias de férias", "Tem 30 dias")
        is True
    )


def test_whitespace_only_sections_produce_no_chunks() -> None:
    """Empty/whitespace sections must not become standalone chunks."""
    from palimpsesto.ingest.chunking import chunk_by_section
    from palimpsesto.ingest.parsing import ParsedDocument, Section

    parsed = ParsedDocument(
        text="",
        sections=[
            Section(title="", content=""),
            Section(title="Heading Only", content=""),
            Section(title="Real", content="body text"),
        ],
    )
    chunks = chunk_by_section(parsed)
    # The fully-empty section is skipped; a heading-only section still
    # emits its title text (non-whitespace content). No chunk is
    # whitespace-only.
    assert all(c.text.strip() for c in chunks)
    assert "Real\nbody text" in [c.text for c in chunks]


def test_metadata_patterns_require_word_boundary() -> None:
    """'Autoridade Tributária' is a real heading, not an author metadata line."""
    from palimpsesto.temporal.align import _is_metadata_section

    assert _is_metadata_section("Autoridade Tributária", "corpo substantivo", None) is False
    assert _is_metadata_section("Autor", "Autor", None) is True


async def test_contradiction_service_does_not_cache_unavailable() -> None:
    """A recovered service must re-evaluate, not serve the cached outage."""
    from palimpsesto.contradictions import service as service_mod
    from palimpsesto.contradictions.candidates import (
        CandidateChunk,
        CandidatePair,
        CandidateResult,
    )
    from palimpsesto.contradictions.service import ContradictionService
    from palimpsesto.llm.nli import UNAVAILABLE as UNAVAIL
    from palimpsesto.llm.nli import NLIResult

    pair = CandidatePair(
        chunk_a=CandidateChunk(1, 1, 1, "Doc A", 1, None, None, "O prazo é 30 dias."),
        chunk_b=CandidateChunk(2, 2, 2, "Doc B", 1, None, None, "O prazo é 60 dias."),
        similarity=0.9,
    )

    # Patch via the module the service actually calls.
    async def _fake_candidates(session: object, **_kw: object) -> CandidateResult:
        del session
        return CandidateResult(pairs=[pair], n_pairs_returned=1, n_chunks=2)

    calls = {"n": 0}

    class _Flaky:
        model = "fake"

        async def predict_batch(self, pairs: list[tuple[str, str]]) -> list[NLIResult]:
            calls["n"] += 1
            if calls["n"] == 1:
                return [NLIResult(label="neutral", score=0.0, nli_status=UNAVAIL)] * len(pairs)
            return [NLIResult(label="contradiction", score=0.99)] * len(pairs)

    orig = service_mod.find_candidates
    service_mod.find_candidates = _fake_candidates  # type: ignore[misc]
    try:
        svc = ContradictionService(session=object(), nli=_Flaky())  # type: ignore[arg-type]
        first = await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", persist=False)
        assert first.error is True
        second = await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", persist=False)
        assert second.error is False
        assert second.n_pairs_cached == 0
        assert second.n_contradictions == 1
    finally:
        service_mod.find_candidates = orig  # type: ignore[misc]


async def test_breaker_stale_record_ignored_while_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale closed-state caller's outcome must not move an open circuit."""
    from palimpsesto.llm import client as cm

    cm.reset_circuit_breakers()
    monkeypatch.setattr(cm.settings, "ollama_circuit_failure_threshold", 1)
    url = "http://ollama.test/api/generate"
    cm._breaker_record(url, success=False)  # opens (threshold=1)
    key = "http://ollama.test"
    assert cm._BREAKERS[key].opened_at is not None
    cm._breaker_record(url, success=True, trial=False)  # stale: ignored
    assert cm._BREAKERS[key].opened_at is not None
    cm._breaker_record(url, success=True, trial=True)  # trial: closes
    assert cm._BREAKERS[key].opened_at is None
    cm.reset_circuit_breakers()


async def test_rate_limit_fails_open_on_store_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A broken rate-limit store must not 500 every request."""
    from palimpsesto.api.ratelimit import RateLimitMiddleware

    monkeypatch.setattr(settings, "rate_limit_enabled", True)

    async def _app(scope: Any, receive: Any, send: Any) -> None:
        return None

    middleware = RateLimitMiddleware(_app)

    class _BoomStore:
        async def check(self, key: str) -> tuple[bool, int]:
            raise RuntimeError("redis down")

        async def reset(self) -> None:
            return None

    middleware._auth = _BoomStore()  # type: ignore[attr-defined]

    async def _downstream(_scope: Any, _receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware.app = _downstream  # type: ignore[attr-defined]
    sent: list[dict[str, Any]] = []

    async def _receive() -> dict[str, Any]:
        return {"type": "http.request"}

    async def _send(message: dict[str, Any]) -> None:
        sent.append(message)

    await middleware(
        {
            "type": "http",
            "method": "GET",
            "path": "/documents",
            "headers": [],
            "client": ("203.0.113.1", 1234),
        },
        _receive,
        _send,
    )
    assert sent[0]["status"] == 200


async def test_erase_tenant_purges_snapshot_files(tmp_path: Path) -> None:
    """Erasure must remove raw snapshot files, not just DB rows."""
    from sqlalchemy import insert, text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from palimpsesto.data_lifecycle import erase_tenant
    from palimpsesto.db.models import Base

    monkeypatch_data_dir = tmp_path / "data"
    snapshots_dir = monkeypatch_data_dir / "snapshots" / "1" / "v1"
    snapshots_dir.mkdir(parents=True)
    raw_file = snapshots_dir / "abc123doc.pdf"
    raw_file.write_bytes(b"%PDF-fake")

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'erase.db'}")
    orig_data_dir = settings.data_dir
    object.__setattr__(settings, "data_dir", monkeypatch_data_dir)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        documents = Base.metadata.tables["documents"]
        versions = Base.metadata.tables["document_versions"]
        async with AsyncSession(engine) as session:
            doc_id = (
                await session.execute(insert(documents).values(title="To Erase", tenant_id="t"))
            ).inserted_primary_key[0]
            await session.execute(
                insert(versions).values(
                    document_id=doc_id,
                    tenant_id="t",
                    version_no=1,
                    content_hash="a" * 64,
                    valid_from=date(2024, 1, 1),
                    valid_to=None,
                    status="vigente",
                    raw_path=str(raw_file),
                )
            )
            await session.commit()
            result = await erase_tenant(
                session,
                "t",
                actor="ops",
                dry_run=False,
                confirm="ERASE t",
            )
            assert result["applied"] is True
            await session.commit()
            remaining = (await session.execute(text("SELECT count(*) FROM documents"))).scalar()
            assert remaining == 0
    finally:
        object.__setattr__(settings, "data_dir", orig_data_dir)
        await engine.dispose()
    assert not raw_file.exists()

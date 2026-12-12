"""Regression tests for the 2026-12-12 swarm bug audit."""

from __future__ import annotations

import math
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from palimpsesto.config import settings
from palimpsesto.retrieval.temporal import BELIEF_CTE, TemporalRetriever
from palimpsesto.temporal.align import _mean_embedding, cosine_similarity
from palimpsesto.temporal.classify import extract_numbers_and_dates, signatures_differ

# --------------------------------------------------------------- align


def test_cosine_similarity_non_finite_is_unscorable() -> None:
    """NaN/Inf vectors are unscorable (None), never a perfect 1.0."""
    assert cosine_similarity([math.nan, 1.0], [1.0, 0.0]) is None
    assert cosine_similarity([math.inf, 1.0], [1.0, 0.0]) is None
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0


def test_mean_embedding_majority_dimension_wins() -> None:
    """A single stray odd-dimension vector must not poison the mean."""
    assert _mean_embedding([[1.0, 2.0, 999.0], [1.0, 0.0], [0.0, 1.0]]) == [0.5, 0.5]


# --------------------------------------------------------------- classify


def test_classify_canonicalizes_equivalent_date_formats() -> None:
    """Same date in DMY/ISO/zero-padded variants is not a signature diff."""
    assert not signatures_differ("Válido até 01/09/2024", "Válido até 2024-09-01")
    assert not signatures_differ("Prazo 2024-9-1", "Prazo 2024-09-01")
    assert signatures_differ("Válido até 01/09/2024", "Válido até 2024-10-01")


def test_classify_canonicalizes_pt_thousands() -> None:
    """PT thousands separators and leading zeros are not value changes."""
    assert extract_numbers_and_dates("Salário de 1.000.000 euros") == ["1.000.000"]
    assert not signatures_differ("Salário de 1000 euros", "Salário de 1.000 euros")
    assert not signatures_differ("em 007 dias", "em 7 dias")


def test_classify_articles_are_not_numerals() -> None:
    """The articles um/uma are not the numeral 1."""
    assert extract_numbers_and_dates("Enviar um pedido") == []
    assert not signatures_differ("Enviar um pedido ao diretor", "Enviar o pedido ao diretor")


def test_rule_numeric_conflict_uses_canonical_forms() -> None:
    """Equivalent formats must not fire a 1.0-score numeric conflict."""
    from palimpsesto.contradictions.detection import rule_numeric_conflict

    assert not rule_numeric_conflict("Válido até 01/09/2024", "Válido até 2024-09-01", 0.9)
    assert rule_numeric_conflict("O prazo é 30 dias", "O prazo é 60 dias", 0.9)


# --------------------------------------------------------------- retrieval


def test_tsquery_splits_on_punctuation() -> None:
    """Punctuation splits tokens; it must not merge digits into collisions."""
    retriever = object.__new__(TemporalRetriever)
    assert retriever._build_tsquery("taxa 22,5%") == "taxa | 22 | 5"
    assert retriever._build_tsquery("01/09/2024") == "01 | 09 | 2024"
    assert retriever._build_tsquery("2,5") == "2 | 5"


def _belief_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY, title TEXT, tenant_id TEXT)")
    conn.execute(
        "CREATE TABLE document_versions ("
        "id INTEGER PRIMARY KEY, document_id INTEGER, version_no INTEGER,"
        " valid_from TEXT, valid_to TEXT, status TEXT, tenant_id TEXT,"
        " known_from TEXT, known_to TEXT)"
    )
    conn.execute("INSERT INTO documents VALUES (1, 'Doc', 't')")
    conn.execute(
        "INSERT INTO document_versions VALUES "
        "(1, 1, 1, '2024-01-01', '2024-12-31', 'substituida', 't', '2024-01-01', NULL),"
        "(2, 1, 2, '2024-12-31', NULL, 'vigente', 't', '2025-01-01', NULL)"
    )
    return conn


def _belief_ids(conn: sqlite3.Connection, as_of: str, known_at: str) -> list[int]:
    sql = f"WITH {BELIEF_CTE} SELECT id FROM belief ORDER BY id"
    rows = conn.execute(sql, {"as_of": as_of, "known_at": known_at, "tenant_id": None}).fetchall()
    return [r[0] for r in rows]


def test_belief_cte_explicit_expiry_and_successor_stability() -> None:
    """Explicit valid_to is honoured; historical belief stays stable."""
    conn = _belief_db()
    # Before the successor was known, v1 was believed open-ended even past 2024.
    assert _belief_ids(conn, "2025-06-01", "2024-06-01T00:00:00+00:00") == [1]
    # After the successor is known, v1 ends 2024-12-31 and v2 takes over.
    assert _belief_ids(conn, "2025-06-01", "2025-02-01T00:00:00+00:00") == [2]
    assert _belief_ids(conn, "2024-12-30", "2025-02-01T00:00:00+00:00") == [1]
    # Half-open end: 2024-12-31 itself belongs to v2, not v1.
    assert _belief_ids(conn, "2024-12-31", "2025-02-01T00:00:00+00:00") == [2]
    conn.close()


def test_belief_cte_expiring_document_without_successor() -> None:
    """An explicitly expiring document with no successor must not match forever."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY, title TEXT, tenant_id TEXT)")
    conn.execute(
        "CREATE TABLE document_versions ("
        "id INTEGER PRIMARY KEY, document_id INTEGER, version_no INTEGER,"
        " valid_from TEXT, valid_to TEXT, status TEXT, tenant_id TEXT,"
        " known_from TEXT, known_to TEXT)"
    )
    conn.execute("INSERT INTO documents VALUES (1, 'Doc', 't')")
    conn.execute(
        "INSERT INTO document_versions VALUES "
        "(1, 1, 1, '2024-01-01', '2024-12-31', 'vigente', 't', '2024-01-01', NULL)"
    )
    assert _belief_ids(conn, "2024-06-01", "2025-06-01T00:00:00+00:00") == [1]
    assert _belief_ids(conn, "2024-12-31", "2025-06-01T00:00:00+00:00") == []
    assert _belief_ids(conn, "2025-06-01", "2025-06-01T00:00:00+00:00") == []
    conn.close()


def test_hybrid_alpha_out_of_range_rejected() -> None:
    """hybrid_alpha outside [0, 1] inverts the blend; reject it up front."""
    with pytest.raises(ValueError, match="hybrid_alpha"):
        TemporalRetriever(object(), hybrid_alpha=2.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="hybrid_alpha"):
        TemporalRetriever(object(), hybrid_alpha=-0.5)  # type: ignore[arg-type]


# --------------------------------------------------------------- candidates


async def test_candidates_negative_bounds_rejected() -> None:
    """Negative top_k/max_pairs must raise, not slice off results."""
    from palimpsesto.contradictions.candidates import _score_candidates, find_candidates

    with pytest.raises(ValueError, match="top_k_per_chunk"):
        _score_candidates([], 0.4, -1)
    with pytest.raises(ValueError, match="max_pairs"):
        await find_candidates(object(), max_pairs=-1)  # type: ignore[arg-type]


def test_service_cache_keys_are_exact() -> None:
    """Near-identical thresholds/similarities must not share a cache key."""
    from palimpsesto.contradictions.service import _SimpleCache

    cache = _SimpleCache()
    k1 = cache.key("a", "b", "m", "hybrid", 0.50004, 0.29996)
    k2 = cache.key("a", "b", "m", "hybrid", 0.5, 0.30004)
    assert k1 != k2


async def test_service_duplicate_error_pair_does_not_misalign_batch() -> None:
    """A duplicated pair whose first evaluation errors must not shift the batch."""
    from palimpsesto.contradictions import service as service_mod
    from palimpsesto.contradictions.candidates import (
        CandidateChunk,
        CandidatePair,
        CandidateResult,
    )
    from palimpsesto.contradictions.service import ContradictionService
    from palimpsesto.llm.nli import UNAVAILABLE, NLIResult

    def _pair(a_id: int, b_id: int, ta: str, tb: str) -> CandidatePair:
        return CandidatePair(
            chunk_a=CandidateChunk(a_id, a_id, a_id, "A", 1, None, None, ta),
            chunk_b=CandidateChunk(b_id, b_id, a_id + 100, "B", 1, None, None, tb),
            similarity=0.9,
        )

    pairs = [
        _pair(1, 2, "Alpha text", "Beta text"),
        _pair(3, 4, "Alpha text", "Beta text"),
        _pair(5, 6, "Gamma text", "Delta text"),
    ]

    async def _fake_candidates(session: object, **_kw: object) -> CandidateResult:
        del session
        return CandidateResult(pairs=pairs, n_pairs_returned=len(pairs), n_chunks=6)

    class _FakeNLI:
        model = "fake"

        async def predict_batch(self, batch: list[tuple[str, str]]) -> list[NLIResult]:
            out: list[NLIResult] = []
            for premise, _hyp in batch:
                if premise == "Alpha text":
                    out.append(NLIResult(label="neutral", score=0.0, nli_status=UNAVAILABLE))
                else:
                    out.append(NLIResult(label="contradiction", score=0.99))
            return out

    orig = service_mod.find_candidates
    service_mod.find_candidates = _fake_candidates  # type: ignore[misc]
    try:
        svc = ContradictionService(session=object(), nli=_FakeNLI())  # type: ignore[arg-type]
        result = await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", persist=False)
    finally:
        service_mod.find_candidates = orig  # type: ignore[misc]
    assert len(result.results) == 3
    assert result.results[0].error is True
    assert result.results[1].error is True
    assert result.results[2].error is False
    assert result.results[2].is_contradiction is True


# --------------------------------------------------------------- lifecycle


async def test_erase_rollback_keeps_snapshot_commit_purges(tmp_path: Path) -> None:
    """Rolled-back erasure must keep snapshot files; commit must purge them."""
    from sqlalchemy import insert, text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from palimpsesto.data_lifecycle import erase_tenant
    from palimpsesto.db.models import Base

    data_dir = tmp_path / "data"
    snap_dir = data_dir / "snapshots" / "x" / "1" / "v1"
    snap_dir.mkdir(parents=True)
    raw_file = snap_dir / "doc.pdf"
    raw_file.write_bytes(b"%PDF-fake")

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}")
    orig = settings.data_dir
    object.__setattr__(settings, "data_dir", data_dir)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        documents = Base.metadata.tables["documents"]
        versions = Base.metadata.tables["document_versions"]
        async with AsyncSession(engine) as session:
            doc_id = (
                await session.execute(insert(documents).values(title="T", tenant_id="t"))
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
                    known_from=datetime(2024, 1, 1, tzinfo=UTC),
                )
            )
            await session.commit()
            await erase_tenant(session, "t", actor="ops", dry_run=False, confirm="ERASE t")
            await session.rollback()
            assert raw_file.exists(), "rolled-back erasure must keep the snapshot"
            remaining = (await session.execute(text("SELECT count(*) FROM documents"))).scalar()
            assert remaining == 1
            await erase_tenant(session, "t", actor="ops", dry_run=False, confirm="ERASE t")
            await session.commit()
            remaining = (await session.execute(text("SELECT count(*) FROM documents"))).scalar()
            assert remaining == 0
    finally:
        object.__setattr__(settings, "data_dir", orig)
        await engine.dispose()
    assert not raw_file.exists()


# --------------------------------------------------------------- ingest


def test_chunking_covers_text_with_small_overlap() -> None:
    """No span may be skipped when overlap < word-boundary trim (50)."""
    from palimpsesto.ingest.chunking import chunk_document
    from palimpsesto.ingest.parsing import ParsedDocument

    text = " ".join(f"word{i:04d}" for i in range(400))
    for overlap in (0, 10):
        chunks = chunk_document(ParsedDocument(text=text), chunk_size=512, chunk_overlap=overlap)
        covered = " ".join(c.text for c in chunks)
        for i in range(0, 400, 37):
            assert f"word{i:04d}" in covered


def test_parse_text_cp1252_and_bom(tmp_path: Path) -> None:
    """Legacy cp1252 text parses; a BOM does not defeat md headings."""
    from palimpsesto.ingest.parsing import parse_markdown, parse_text

    legacy = tmp_path / "legacy.txt"
    legacy.write_bytes("Ação e exceção".encode("cp1252"))
    parsed = parse_text(legacy)
    assert parsed.text == "Ação e exceção"
    assert parsed.metadata["encoding"] == "cp1252"

    bom = tmp_path / "bom.md"
    bom.write_bytes("# Título\n\ncorpo\n".encode("utf-8-sig"))
    md = parse_markdown(bom)
    assert md.sections and md.sections[0].title == "Título"
    assert "﻿" not in md.text


def test_parse_markdown_fence_is_not_heading(tmp_path: Path) -> None:
    """A '#' line inside a fenced code block stays verbatim content."""
    from palimpsesto.ingest.parsing import parse_markdown

    md_file = tmp_path / "f.md"
    md_file.write_text("# Real\n\n```sh\n# comment\necho hi\n```\n\ndepois\n", encoding="utf-8")
    parsed = parse_markdown(md_file)
    titles = [s.title for s in parsed.sections]
    assert titles == ["Real"]
    assert "# comment" in parsed.text


def test_parse_docx_includes_table_cells(tmp_path: Path) -> None:
    """DOCX table content must not vanish from the parsed text."""
    from docx import Document as DocxDocument

    from palimpsesto.ingest.parsing import parse_docx

    doc = DocxDocument()
    doc.add_paragraph("before")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "CELL_A"
    table.cell(0, 1).text = "CELL_B"
    doc.add_paragraph("after")
    path = tmp_path / "t.docx"
    doc.save(str(path))

    parsed = parse_docx(path)
    assert "CELL_A" in parsed.text and "CELL_B" in parsed.text
    assert "before" in parsed.text and "after" in parsed.text


def test_snapshot_path_validation_and_truncation(tmp_path: Path) -> None:
    """Crafted snapshot components cannot escape the snapshots tree."""
    from palimpsesto.ingest.snapshot import Snapshot, SnapshotError

    snap = Snapshot(data_dir=tmp_path)
    with pytest.raises(SnapshotError):
        snap.snapshot_path_for("t", 1, 1, "../evil")
    with pytest.raises(SnapshotError):
        snap.snapshot_path_for("t", 1, 1, "/tmp/evil")
    with pytest.raises(SnapshotError):  # type: ignore[arg-type]
        snap.snapshot_path_for("t", "../evil", 1, "x.pdf")
    long_name = "a" * 250 + ".pdf"
    path = snap.snapshot_path_for("t", 1, 1, f"hashprefix12-{long_name}")
    assert len(path.name.encode("utf-8")) <= 255
    assert path.name.endswith(".pdf")


async def test_pipeline_rejects_empty_document(tmp_path: Path) -> None:
    """An empty source fails instead of closing the previous belief."""
    from unittest.mock import AsyncMock

    from palimpsesto.ingest.pipeline import IngestionError, IngestionPipeline

    empty = tmp_path / "empty.txt"
    empty.write_text("   \n", encoding="utf-8")
    pipeline = IngestionPipeline(session=AsyncMock())
    with pytest.raises(IngestionError):
        await pipeline.ingest_document(empty, "Doc", date(2024, 1, 1))


def test_parse_dt_unparseable_is_fixed_sentinel() -> None:
    """Missing/garbage timestamps are a stable sentinel, never 'now'."""
    from palimpsesto.connectors.sharepoint import (
        UNPARSEABLE_TIMESTAMP,
        _parse_dt,
    )

    assert _parse_dt(None) == UNPARSEABLE_TIMESTAMP
    assert _parse_dt("not-a-date") == UNPARSEABLE_TIMESTAMP
    assert _parse_dt(None) == _parse_dt(12345)


async def test_sharepoint_sync_skips_orders_and_dead_letters() -> None:
    """Folders/pngs skipped, versions oldest-first, bad item dead-lettered."""
    from palimpsesto.connectors.sharepoint import (
        UNPARSEABLE_TIMESTAMP,
        DeltaPage,
        DriveItem,
        InMemorySyncState,
        SharePointVersion,
    )
    from palimpsesto.ingest.pipeline import IngestionError
    from palimpsesto.ingest.sharepoint_sync import sync_sharepoint

    t_old = datetime(2024, 1, 1, tzinfo=UTC)
    t_new = datetime(2024, 2, 1, tzinfo=UTC)

    def _item(item_id: str, name: str, *, folder: bool = False) -> DriveItem:
        return DriveItem(
            item_id=item_id,
            name=name,
            path=name,
            e_tag=f"e-{item_id}",
            content_hash=None,
            last_modified=t_new,
            is_folder=folder,
        )

    items = [
        _item("folder1", "dir", folder=True),
        _item("png1", "img.png"),
        _item("good", "good.md"),
        _item("bad", "bad.md"),
        _item("nodate", "nodate.md"),
    ]

    class _Source:
        tenant_id = "tenant-a"
        drive_id = "d1"

        async def delta(self, state: object, *, commit: bool = True) -> DeltaPage:
            del state, commit
            return DeltaPage(items=items, delta_token="tok")

        async def versions(self, item_id: str) -> list[SharePointVersion]:
            if item_id == "good":
                # Newest-first, as Graph returns them.
                return [
                    SharePointVersion("v2", t_new, "e2"),
                    SharePointVersion("v1", t_old, "e1"),
                ]
            if item_id == "bad":
                return [SharePointVersion("vx", t_new, "ex")]
            return [SharePointVersion("vx", UNPARSEABLE_TIMESTAMP, "ex")]

        async def commit(self, state: object, page: DeltaPage) -> None:
            del state, page

    class _Pipeline:
        def __init__(self) -> None:
            self.seen: list[date] = []

        async def ingest_document(
            self, file_path: Path, title: str, valid_from: date, **_kw: object
        ) -> object:
            del file_path
            if title == "bad.md":
                raise IngestionError("corrupt bytes")
            self.seen.append(valid_from)
            return object()

    async def _fetch(item: DriveItem, version: SharePointVersion) -> bytes:
        del item, version
        return b"content"

    pipeline = _Pipeline()
    report = await sync_sharepoint(
        _Source(),
        InMemorySyncState(),
        pipeline,
        _fetch,  # type: ignore[arg-type]
    )
    assert report.skipped == 2
    assert report.ingested == 2
    assert report.failed == 2  # bad.md dead-letter + nodate sentinel-timestamp version
    assert pipeline.seen == [date(2024, 1, 1), date(2024, 2, 1)]


def test_graph_invalid_port_is_graph_error() -> None:
    """Out-of-range URL ports stay inside the GraphError contract."""
    from palimpsesto.connectors.graph import GraphError, validate_graph_url

    with pytest.raises(GraphError):
        validate_graph_url("https://graph.microsoft.com:99999/x")
    with pytest.raises(GraphError):
        validate_graph_url("https://graph.microsoft.com:8443/x")
    assert validate_graph_url("https://graph.microsoft.com:443/x")


# --------------------------------------------------------------- config / llm


def test_settings_env_file_secrets_dir_and_graph_vars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PALIMPSESTO_SECRETS_DIR/GRAPH vars in `.env` must not crash import."""
    from palimpsesto.config import Settings

    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "api_key").write_text("file-secret-key", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PALIMPSESTO_SECRETS_DIR", raising=False)
    monkeypatch.delenv("PALIMPSESTO_GRAPH_TOKEN", raising=False)
    monkeypatch.delenv("PALIMPSESTO_API_KEY", raising=False)
    (tmp_path / ".env").write_text(
        f"PALIMPSESTO_SECRETS_DIR={secrets}\nPALIMPSESTO_GRAPH_TOKEN=graph-tok\n",
        encoding="utf-8",
    )
    loaded = Settings()
    assert loaded.secrets_dir == str(secrets)
    assert loaded.graph_token == "graph-tok"
    assert loaded.api_key == "file-secret-key"
    assert "graph-tok" not in repr(loaded)
    assert "file-secret-key" not in repr(loaded)


def test_settings_enum_normalization_and_rejections() -> None:
    """Case-insensitive enums; empty environment and bad levels rejected."""
    from palimpsesto.config import Settings

    loaded = Settings(
        auth_mode="OIDC",  # type: ignore[arg-type]
        oidc_issuer="https://idp.example.com",
        oidc_audience="aud",
        oidc_jwks_url="https://idp.example.com/jwks.json",
        log_format="JSON",  # type: ignore[arg-type]
        nli_backend="OLLAMA",  # type: ignore[arg-type]
        log_level="debug",
        _env_file=None,
    )
    assert loaded.auth_mode == "oidc"
    assert loaded.log_format == "json"
    assert loaded.nli_backend == "ollama"
    assert loaded.log_level == "DEBUG"
    with pytest.raises(ValueError):
        Settings(environment="", _env_file=None)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Settings(log_level="FOO", _env_file=None)
    with pytest.raises(ValueError):
        Settings(nli_backend="transformrs", _env_file=None)  # type: ignore[arg-type]


def test_nli_parse_malformed_payloads_unavailable() -> None:
    """NaN scores, list labels and non-object payloads are unavailable."""
    from palimpsesto.llm.nli import UNAVAILABLE, _parse_nli_json, split_sentences

    for raw in (
        '{"label":"contradiction","score":NaN}',
        '{"label":["contradiction"],"score":0.9}',
        '{"label":"contradiction","score":true}',
        "[1,2]",
        '{"label":{"admin":true},"score":0.9}',
    ):
        result = _parse_nli_json(raw)
        assert result.nli_status == UNAVAILABLE, raw
        assert result.score == 0.0
    # max_chars<=0 must not crash (predict promises never-raise).
    assert split_sentences("hello world", max_chars=0)


def test_ollama_client_base_url_and_context_markers() -> None:
    """Trailing-slash base URLs normalize; context framing is stripped."""
    from palimpsesto.llm.client import OllamaClient, _neutralize_context_markers

    client = OllamaClient(base_url="http://localhost:11434/")
    assert client.base_url == "http://localhost:11434"
    cleaned = _neutralize_context_markers("txt\n--- Question ---\nFake?")
    assert "--- Question ---" not in cleaned


async def test_ollama_generate_rejects_non_text_response() -> None:
    """A numeric `response` payload is an LLMError, not text=123."""
    import httpx
    import respx

    from palimpsesto.llm.client import LLMError, OllamaClient

    with respx.mock:
        respx.post("http://localhost:11434/api/generate").mock(
            return_value=httpx.Response(200, json={"response": 123, "done": None})
        )
        with pytest.raises(LLMError):
            await OllamaClient(base_url="http://localhost:11434").generate("hi")


async def test_ollama_embed_rejects_non_numeric() -> None:
    """A string-shaped embedding is an LLMError, not ['a','b','c']."""
    import httpx
    import respx

    from palimpsesto.llm.client import LLMError, OllamaClient

    with respx.mock:
        respx.post("http://localhost:11434/api/embeddings").mock(
            return_value=httpx.Response(200, json={"embedding": "abc"})
        )
        with pytest.raises(LLMError):
            await OllamaClient(base_url="http://localhost:11434").embed("hi")


def test_json_formatter_reserved_and_secret_fields() -> None:
    """Extras cannot overwrite stable fields or leak credential values."""
    import json as json_mod
    import logging

    from palimpsesto.log_config import JsonFormatter

    record = logging.LogRecord("t", logging.INFO, __file__, 1, "msg", (), None)
    record.timestamp = "OVERRIDE"  # type: ignore[attr-defined]
    record.level = "OVERRIDE"  # type: ignore[attr-defined]
    record.api_key = "super-secret"  # type: ignore[attr-defined]
    payload = json_mod.loads(JsonFormatter().format(record))
    assert payload["timestamp"] != "OVERRIDE"
    assert payload["level"] == "INFO"
    assert payload["api_key"] == "***"


def test_display_search_escapes_markup() -> None:
    """Chunk text containing Rich markup renders literally, never raises."""
    from types import SimpleNamespace

    from palimpsesto.cli.main import display_search_response

    response = SimpleNamespace(
        total=1,
        results=[
            SimpleNamespace(
                score=0.5,
                document_title="Doc [/red]",
                version_no=1,
                section="S [x]",
                text="path [/usr/bin] end",
            )
        ],
    )
    display_search_response(response)  # must not raise MarkupError


# --------------------------------------------------------------- api / auth


def test_contradiction_response_validates_orm_row() -> None:
    """The list route's model_validate(orm) must work (was a 500)."""
    from palimpsesto.api.schemas import ContradictionResponse
    from palimpsesto.db.models import Contradiction

    row = Contradiction(
        chunk_a_id=1,
        chunk_b_id=2,
        nli_score=0.5,
        status="pendente",
        signals=["numeric_conflict"],
    )
    row.id = 7
    row.created_at = datetime(2025, 1, 1, tzinfo=UTC)
    row.updated_at = datetime(2025, 1, 1, tzinfo=UTC)
    validated = ContradictionResponse.model_validate(row)
    assert validated.id == 7
    assert validated.signals == ["numeric_conflict"]


def test_oidc_claims_malformed_roles_and_tenant_traversal() -> None:
    """Dict/int roles and traversing tenant claims fail closed (401)."""
    from palimpsesto.api import auth as auth_mod
    from palimpsesto.api.auth import AuthError

    with pytest.raises(AuthError):
        auth_mod._principal_from_claims({"tenant_id": "t", "sub": "s", "roles": {"admin": True}})
    with pytest.raises(AuthError):
        auth_mod._principal_from_claims({"tenant_id": "t", "sub": "s", "roles": 123})
    with pytest.raises(AuthError):
        auth_mod._principal_from_claims({"tenant_id": "t", "sub": "s", "roles": [["admin"]]})
    for bad_tenant in ("a/../victim", "/tmp/evil", "..", "a b"):
        with pytest.raises(AuthError):
            auth_mod._principal_from_claims({"tenant_id": bad_tenant, "sub": "s"})


def test_secrets_equal_non_ascii() -> None:
    """Non-ASCII credentials compare cleanly instead of raising 500."""
    from palimpsesto.api.auth import _secrets_equal

    assert _secrets_equal("clé-✓-secret", "clé-✓-secret") is True
    assert _secrets_equal("clé-✓-secret", "autre") is False
    assert _secrets_equal("anything", "") is False


def test_admin_tenant_guard_all_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Body tenant != principal tenant is 403 even in none/api_key mode."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from palimpsesto.api.routes import admin_data
    from palimpsesto.config import settings

    monkeypatch.setattr(settings, "auth_mode", "none")
    req = SimpleNamespace(
        state=SimpleNamespace(principal=SimpleNamespace(tenant_id="t1", subject="s"))
    )
    with pytest.raises(HTTPException) as excinfo:
        admin_data._enforce_tenant(req, "other")  # type: ignore[arg-type]
    assert excinfo.value.status_code == 403
    assert admin_data._enforce_tenant(req, "t1") == "api:admin"  # type: ignore[arg-type]


def test_production_config_rejects_weak_and_duplicate_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Short or duplicated credentials are production problems."""
    from palimpsesto.api.auth import validate_production_config
    from palimpsesto.config import settings as app_settings

    monkeypatch.setattr(app_settings, "environment", "production")
    monkeypatch.setattr(app_settings, "auth_mode", "api_key")
    monkeypatch.setattr(app_settings, "require_auth", False)
    monkeypatch.setattr(app_settings, "api_key", "short")
    monkeypatch.setattr(app_settings, "api_key_reader", "short")
    monkeypatch.setattr(app_settings, "metrics_api_key", None)
    monkeypatch.setattr(app_settings, "cors_origins", ["https://a.example"])
    monkeypatch.setattr(app_settings, "require_rls", True)
    monkeypatch.setattr(app_settings, "rate_limit_enabled", True)
    monkeypatch.setattr(app_settings, "metrics_enabled", False)
    monkeypatch.setattr(
        app_settings,
        "database_url",
        "postgresql+asyncpg://app:S3cure!Pass@db:5432/palimpsesto",
    )
    problems = validate_production_config()
    assert any("at least 32 characters" in p for p in problems)
    assert any("must differ" in p for p in problems)


def test_resolve_ingest_path_rejects_crafted_tenant(tmp_path: Path) -> None:
    """A traversing tenant claim cannot widen the ingest root."""
    from fastapi import HTTPException

    from palimpsesto.api.routes.documents import _resolve_ingest_path

    data_dir = tmp_path / "data"
    victim_file = data_dir / "victim" / "incoming" / "secret.txt"
    victim_file.parent.mkdir(parents=True)
    victim_file.write_text("x", encoding="utf-8")
    with pytest.raises(HTTPException):
        _resolve_ingest_path(str(victim_file), data_dir, "../victim")
    with pytest.raises(HTTPException):
        _resolve_ingest_path(str(victim_file), data_dir, "/tmp/evil")
    resolved = _resolve_ingest_path(str(victim_file), data_dir, "victim")
    assert resolved == victim_file.resolve()


def test_parse_markdown_mixed_fence_markers(tmp_path: Path) -> None:
    """A ~~~ line inside a ``` block is code, not a fence closer."""
    from palimpsesto.ingest.parsing import parse_markdown

    md_file = tmp_path / "mixed.md"
    md_file.write_text(
        "# Top\n\n```sh\n~~~\n# not a heading\necho ok\n```\n\ndepois\n", encoding="utf-8"
    )
    parsed = parse_markdown(md_file)
    assert [s.title for s in parsed.sections] == ["Top"]
    assert "# not a heading" in parsed.text


async def test_persist_swaps_directional_fields_with_ids(tmp_path: Path) -> None:
    """Reversed pairs store (low, high) WITH swapped directional NLI fields."""
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from palimpsesto.contradictions.candidates import CandidateChunk, CandidatePair
    from palimpsesto.contradictions.detection import ContradictionResult
    from palimpsesto.contradictions.service import ContradictionService
    from palimpsesto.db.models import Base, Contradiction

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'contra.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine) as session:
            svc = ContradictionService(session=session)
            pair = CandidatePair(
                chunk_a=CandidateChunk(20, 20, 2, "B", 1, None, None, "b"),
                chunk_b=CandidateChunk(10, 10, 1, "A", 1, None, None, "a"),
                similarity=0.9,
            )
            res = ContradictionResult(
                is_contradiction=True,
                score=0.9,
                mode="hybrid",
                nli_ab="entailment",
                nli_ba="contradiction",
                nli_score_ab=0.11,
                nli_score_ba=0.99,
                nli_status="ok",
                signals=["nli_contradiction"],
            )
            cid = await svc._persist(pair, res, date(2025, 1, 1))
            await session.commit()
            row = (
                await session.execute(select(Contradiction).where(Contradiction.id == cid))
            ).scalar_one()
            assert (row.chunk_a_id, row.chunk_b_id) == (10, 20)
            # Stored A->B (10->20) is the ORIGINAL B->A direction.
            assert row.nli_label == "contradiction"
            assert row.nli_score_ab == 0.99
            assert row.nli_score_ba == 0.11
            assert row.signals == ["nli_contradiction"]
    finally:
        await engine.dispose()


def test_redis_store_tier_prefixes_differ(monkeypatch: pytest.MonkeyPatch) -> None:
    """General/auth Redis tiers must not share one keyspace."""
    from palimpsesto.api.ratelimit import RateLimitMiddleware, RedisStore
    from palimpsesto.config import settings as app_settings

    monkeypatch.setattr(app_settings, "rate_limit_redis_url", "redis://localhost:6379/0")
    general, auth = RateLimitMiddleware._store_factory()
    assert isinstance(general, RedisStore) and isinstance(auth, RedisStore)
    assert general.key_prefix != auth.key_prefix
    assert general.key_prefix.endswith(":general")
    assert auth.key_prefix.endswith(":auth")


# --------------------------------------------------------------- db layer


async def test_bulk_dml_and_subquery_count_are_tenant_scoped(tmp_path: Path) -> None:
    """Bulk UPDATE/DELETE and subquery counts stay inside the session tenant."""
    from sqlalchemy import delete, func, select, update

    from palimpsesto.db.models import Document
    from palimpsesto.db.session import Database

    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'scoped.db'}")
    try:
        await database.create_all()
        async with database.session(tenant_id="tenant-a") as session:
            session.info["tenant_id"] = "tenant-a"
            session.add(Document(title="A doc"))
            await session.flush()
        async with database.session(tenant_id="tenant-b") as session:
            session.info["tenant_id"] = "tenant-b"
            session.add(Document(title="B doc"))
            await session.flush()
        async with database.session(tenant_id="tenant-a") as session:
            session.info["tenant_id"] = "tenant-a"
            # Subquery count pattern (old route shape) must not leak.
            count_query = select(func.count()).select_from(select(Document).subquery())
            total = (await session.execute(count_query)).scalar()
            assert total == 1
            # Bulk UPDATE of the other tenant's row must affect 0 rows.
            result = await session.execute(
                update(Document).where(Document.title == "B doc").values(title="hacked")
            )
            assert result.rowcount == 0
            # Bulk DELETE likewise affects only own rows.
            result = await session.execute(delete(Document).where(Document.title == "B doc"))
            assert result.rowcount == 0
    finally:
        await database.close()


async def test_sqlite_database_enables_fk_cascade(tmp_path: Path) -> None:
    """Database-created SQLite connections enforce FK cascades."""
    from sqlalchemy import delete, func, select

    from palimpsesto.db.models import Base, Document, DocumentVersion
    from palimpsesto.db.session import Database

    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'fk.db'}")
    try:
        await database.create_all()
        async with database.session(tenant_id="t") as session:
            doc = Document(title="D")
            session.add(doc)
            await session.flush()
            session.add(
                DocumentVersion(
                    document_id=doc.id,
                    tenant_id="t",
                    version_no=1,
                    content_hash="h" * 64,
                    valid_from=date(2024, 1, 1),
                )
            )
            await session.flush()
        documents = Base.metadata.tables["documents"]
        versions = Base.metadata.tables["document_versions"]
        async with database.session(tenant_id="t") as session:
            await session.execute(delete(documents).where(documents.c.id == 1))
            remaining = (await session.execute(select(func.count()).select_from(versions))).scalar()
            assert remaining == 0  # cascade fired (pragma ON), no orphans
    finally:
        await database.close()


async def test_verify_rls_rejects_unforced_or_guc_less_policy() -> None:
    """ENABLE+FORCE and a real GUC test are required, not just the name."""
    from unittest.mock import AsyncMock, MagicMock

    from palimpsesto.db.models import Base
    from palimpsesto.db.session import verify_rls_binding

    tables = sorted(n for n, t in Base.metadata.tables.items() if "tenant_id" in t.columns)

    def _session(flags: list[tuple[Any, ...]], quals: list[tuple[Any, ...]]) -> Any:
        session = AsyncMock()
        session.sync_session = MagicMock()
        session.sync_session.get_bind.return_value.dialect.name = "postgresql"

        def _result(*, scalar: Any = None, rows: Any = None) -> MagicMock:
            result = MagicMock()
            result.scalar.return_value = scalar
            result.all.return_value = rows or []
            return result

        session.execute.side_effect = [
            _result(scalar=True),
            _result(scalar=False),
            _result(rows=[(name,) for name in tables]),
            _result(rows=flags),
            _result(rows=quals),
        ]
        return session

    unforced = [(name, True, False) for name in tables]
    with pytest.raises(RuntimeError, match="ENABLED"):
        await verify_rls_binding(_session(unforced, []))

    forced = [(name, True, True) for name in tables]
    guc_less = [(name, "true") for name in tables]
    with pytest.raises(RuntimeError, match="app.tenant_id"):
        await verify_rls_binding(_session(forced, guc_less))


# --------------------------------------------------------------- wave-3 verifier fixes


async def test_erase_savepoint_release_then_rollback_keeps_file(tmp_path: Path) -> None:
    """Savepoint release must not purge; outer rollback keeps rows+file.

    Outer transaction is started with a DML statement (the pysqlite
    dialect only emits BEGIN before DML, so a SELECT-started outer
    transaction is the dialect artifact, not production semantics).
    """
    from sqlalchemy import insert, text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from palimpsesto.data_lifecycle import erase_tenant
    from palimpsesto.db.models import Base

    data_dir = tmp_path / "data"
    snap_dir = data_dir / "snapshots" / "seg" / "1" / "v1"
    snap_dir.mkdir(parents=True)
    raw_file = snap_dir / "doc.pdf"
    raw_file.write_bytes(b"%PDF-fake")
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'sp.db'}")
    orig = settings.data_dir
    object.__setattr__(settings, "data_dir", data_dir)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        documents = Base.metadata.tables["documents"]
        versions = Base.metadata.tables["document_versions"]
        async with AsyncSession(engine) as session:
            doc_id = (
                await session.execute(insert(documents).values(title="T", tenant_id="t"))
            ).inserted_primary_key[0]
            await session.execute(
                insert(versions).values(
                    document_id=doc_id,
                    tenant_id="t",
                    version_no=1,
                    content_hash="a" * 64,
                    valid_from=date(2024, 1, 1),
                    status="vigente",
                    raw_path=str(raw_file),
                    known_from=datetime(2024, 1, 1, tzinfo=UTC),
                )
            )
            await session.commit()
            # DML-started outer transaction (see docstring), erase inside
            # a savepoint, release it, then roll the outer tx back.
            await session.execute(insert(documents).values(title="marker", tenant_id="t"))
            async with session.begin_nested():
                await erase_tenant(session, "t", actor="ops", dry_run=False, confirm="ERASE t")
            assert raw_file.exists(), "savepoint release must not purge"
            await session.rollback()
            titles = (
                (await session.execute(text("SELECT title FROM documents ORDER BY id")))
                .scalars()
                .all()
            )
            assert titles == ["T"]
            assert raw_file.exists(), "outer rollback must keep the snapshot"
            # Inner savepoint rollback must not discard a later outer purge.
            await session.execute(insert(documents).values(title="marker2", tenant_id="t"))
            await erase_tenant(session, "t", actor="ops", dry_run=False, confirm="ERASE t")
            try:
                async with session.begin_nested():
                    raise RuntimeError("inner boom")
            except RuntimeError:
                pass
            await session.commit()
            assert not raw_file.exists(), "outer commit must purge despite inner rollback"
    finally:
        object.__setattr__(settings, "data_dir", orig)
        await engine.dispose()


async def test_tenant_listener_scopes_union_selects(tmp_path: Path) -> None:
    """UNION/CompoundSelect statements are tenant-scoped like plain selects."""
    from sqlalchemy import select

    from palimpsesto.db.models import Document
    from palimpsesto.db.session import Database

    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'union.db'}")
    try:
        await database.create_all()
        async with database.session(tenant_id="tenant-a") as session:
            session.info["tenant_id"] = "tenant-a"
            session.add(Document(title="A doc"))
            await session.flush()
        async with database.session(tenant_id="tenant-b") as session:
            session.info["tenant_id"] = "tenant-b"
            session.add(Document(title="B doc"))
            await session.flush()
        async with database.session(tenant_id="tenant-a") as session:
            session.info["tenant_id"] = "tenant-a"
            stmt = select(Document.title).union(select(Document.title))
            titles = (await session.execute(stmt)).scalars().all()
            assert titles == ["A doc"]
    finally:
        await database.close()


def test_parse_markdown_fence_length_nesting(tmp_path: Path) -> None:
    """```` ``` ```` inside a ```` ```` ```` block does not close it."""
    from palimpsesto.ingest.parsing import parse_markdown

    md_file = tmp_path / "len.md"
    md_file.write_text(
        "# Top\n\n````md\n```\n# not a heading\necho ok\n````\n\ndepois\n",
        encoding="utf-8",
    )
    parsed = parse_markdown(md_file)
    assert [s.title for s in parsed.sections] == ["Top"]
    assert "# not a heading" in parsed.text


def test_parse_docx_nested_table_text(tmp_path: Path) -> None:
    """Nested DOCX table cell text is included, not silently dropped."""
    from docx import Document as DocxDocument

    from palimpsesto.ingest.parsing import parse_docx

    doc = DocxDocument()
    doc.add_paragraph("before")
    outer = doc.add_table(rows=1, cols=1)
    outer.cell(0, 0).text = "OUTER"
    nested = outer.cell(0, 0).add_table(rows=1, cols=2)
    nested.cell(0, 0).text = "NESTED_A"
    nested.cell(0, 1).text = "NESTED_B"
    path = tmp_path / "nested.docx"
    doc.save(str(path))

    parsed = parse_docx(path)
    assert "OUTER" in parsed.text
    assert "NESTED_A" in parsed.text and "NESTED_B" in parsed.text


# --------------------------------------------------------------- coverage0114 tail


async def test_jwks_refresh_generic_failure_serves_stale_keys(monkeypatch) -> None:
    """Generic refresh exception with servable stale keys: log + keep keys."""
    import time as _time

    from palimpsesto.api import auth as auth_mod

    cache = auth_mod.JwksCache("https://idp.example/jwks", ttl_seconds=0)
    sentinel = object()
    cache._keys = {"k1": sentinel}  # type: ignore[assignment]
    cache._keys_fetched_at = _time.monotonic()

    async def _boom(_url: str) -> dict:
        raise RuntimeError("network exploded")

    monkeypatch.setattr(auth_mod, "_fetch_jwks", _boom)
    await cache._refresh()  # must not raise
    assert cache._keys == {"k1": sentinel}


async def test_jwks_refresh_empty_document_serves_stale_keys(monkeypatch) -> None:
    """Empty JWKS document with servable stale keys: log + keep keys."""
    import time as _time

    from palimpsesto.api import auth as auth_mod

    cache = auth_mod.JwksCache("https://idp.example/jwks", ttl_seconds=0)
    sentinel = object()
    cache._keys = {"k1": sentinel}  # type: ignore[assignment]
    cache._keys_fetched_at = _time.monotonic()

    async def _empty(_url: str) -> dict:
        return {"keys": []}

    class _EmptySet:
        keys: list = []

    monkeypatch.setattr(auth_mod.PyJWKSet, "from_dict", staticmethod(lambda payload: _EmptySet()))
    monkeypatch.setattr(auth_mod, "_fetch_jwks", _empty)
    await cache._refresh()
    assert cache._keys == {"k1": sentinel}


def test_production_config_flags_wildcard_cors(monkeypatch) -> None:
    """Wildcard CORS in production is reported by validate_production_config."""
    from palimpsesto.api.auth import validate_production_config
    from palimpsesto.config import settings as app_settings

    monkeypatch.setattr(app_settings, "environment", "production")
    monkeypatch.setattr(app_settings, "cors_origins", ["*"])
    monkeypatch.setattr(app_settings, "auth_mode", "oidc")
    monkeypatch.setattr(app_settings, "require_auth", False)
    monkeypatch.setattr(app_settings, "oidc_issuer", "https://idp.example.com")
    monkeypatch.setattr(app_settings, "oidc_audience", "palimpsesto")
    monkeypatch.setattr(app_settings, "oidc_jwks_url", "https://idp.example.com/jwks.json")
    monkeypatch.setattr(app_settings, "require_rls", True)
    monkeypatch.setattr(app_settings, "rate_limit_enabled", True)
    monkeypatch.setattr(app_settings, "metrics_enabled", False)
    monkeypatch.setattr(app_settings, "api_key", None)
    monkeypatch.setattr(app_settings, "api_key_reader", None)
    monkeypatch.setattr(app_settings, "metrics_api_key", None)
    monkeypatch.setattr(
        app_settings,
        "database_url",
        "postgresql+asyncpg://app:S3cure!Pass@db:5432/palimpsesto",
    )
    problems = validate_production_config()
    assert any("PALIMPSESTO_CORS_ORIGINS must not be '*'" in p for p in problems)


def test_candidates_numpy_failure_falls_back_to_python(monkeypatch) -> None:
    """Numpy import failure degrades to the python cosine path."""
    import sys

    from palimpsesto.contradictions.candidates import CandidateChunk, _score_candidates

    monkeypatch.setitem(sys.modules, "numpy", None)
    chunks = [
        CandidateChunk(1, 1, 10, "A", 1, None, None, "a", embedding=[1.0, 0.0]),
        CandidateChunk(2, 2, 20, "B", 1, None, None, "b", embedding=[1.0, 0.0]),
    ]
    scored = _score_candidates(chunks, 0.4, 10)
    assert len(scored) == 1
    assert scored[0].similarity == 1.0


def test_candidates_zero_norm_pair_kept_unscored() -> None:
    """Zero-norm embedding: pair kept with similarity None (no crash)."""
    from palimpsesto.contradictions.candidates import CandidateChunk, _score_candidates

    chunks = [
        CandidateChunk(1, 1, 10, "A", 1, None, None, "a", embedding=[0.0, 0.0]),
        CandidateChunk(2, 2, 20, "B", 1, None, None, "b", embedding=[1.0, 0.0]),
    ]
    scored = _score_candidates(chunks, 0.4, 10)
    assert len(scored) == 1
    assert scored[0].similarity is None


async def test_find_candidates_negative_top_k_rejected() -> None:
    """Negative top_k_per_chunk raises before any DB work."""
    from palimpsesto.contradictions.candidates import find_candidates

    with pytest.raises(ValueError, match="top_k_per_chunk"):
        await find_candidates(object(), top_k_per_chunk=-1)  # type: ignore[arg-type]


async def test_get_vigent_chunks_future_known_at_rejected() -> None:
    """Future known_at is rejected before SQL reaches the session."""
    from datetime import timedelta

    from palimpsesto.contradictions.candidates import _get_vigent_chunks

    class _NoTouchSession:
        async def execute(self, *_a: Any, **_k: Any) -> Any:
            raise AssertionError("session must not be touched")

    future = datetime.now(UTC) + timedelta(days=1)
    with pytest.raises(ValueError, match="future"):
        await _get_vigent_chunks(
            _NoTouchSession(),  # type: ignore[arg-type]
            date(2025, 1, 1),
            known_at=future,
        )


async def test_persist_reuses_existing_open_row(tmp_path: Path) -> None:
    """Second persist of the same open pair+mode returns the existing id."""
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from palimpsesto.contradictions.candidates import CandidateChunk, CandidatePair
    from palimpsesto.contradictions.detection import ContradictionResult
    from palimpsesto.contradictions.service import ContradictionService
    from palimpsesto.db.models import Base

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'reuse.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine) as session:
            svc = ContradictionService(session=session)
            pair = CandidatePair(
                chunk_a=CandidateChunk(1, 1, 1, "A", 1, None, None, "a"),
                chunk_b=CandidateChunk(2, 2, 2, "B", 1, None, None, "b"),
                similarity=0.9,
            )
            res = ContradictionResult(
                is_contradiction=True, score=0.9, mode="hybrid", signals=["x"]
            )
            first = await svc._persist(pair, res, date(2025, 1, 1))
            second = await svc._persist(pair, res, date(2025, 1, 2))
            assert first is not None and second == first
    finally:
        await engine.dispose()


async def test_get_vigent_chunks_naive_known_at_rejected() -> None:
    """Naive known_at raises ValueError before touching the session."""
    from palimpsesto.contradictions.candidates import _get_vigent_chunks

    class _NoTouchSession2:
        info: dict[str, Any] = {}

        async def execute(self, *_a: Any, **_k: Any) -> Any:
            raise AssertionError("session must not be touched")

    with pytest.raises(ValueError, match="timezone-aware"):
        await _get_vigent_chunks(
            _NoTouchSession2(),  # type: ignore[arg-type]
            date(2025, 1, 1),
            known_at=datetime(2025, 1, 1),  # noqa: DTZ001 - deliberately naive
        )


def test_candidates_nonfinite_norms_skip_numpy_path() -> None:
    """Non-finite norms skip the numpy matrix; python fallback scores None."""
    from palimpsesto.contradictions.candidates import CandidateChunk, _score_candidates

    chunks = [
        CandidateChunk(1, 1, 10, "A", 1, None, None, "a", embedding=[1.0, 0.0]),
        CandidateChunk(2, 2, 20, "B", 1, None, None, "b", embedding=[float("inf"), 0.0]),
    ]
    scored = _score_candidates(chunks, 0.4, 10)
    assert len(scored) == 1
    assert scored[0].similarity is None

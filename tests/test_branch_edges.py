"""Targeted branch tests to close partial-branch gaps."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from palimpsesto.ingest import parsing as parsing_mod
from palimpsesto.ingest.chunking import _split_text
from palimpsesto.ingest.parsing import ParseError, _is_section_header, parse_markdown, parse_text
from palimpsesto.ingest.snapshot import Snapshot
from palimpsesto.llm.nli import NLIResult, OllamaNLIClassifier, split_sentences

# ---------------- parsing ----------------


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("x" * 81, False),  # too long
        ("SECÇÃO PRINCIPAL", True),  # uppercase
        ("1. Objeto", True),  # numbered
        ("Nota importante:", True),  # short colon line
        ("uma frase normal sem nada especial", False),
        ("ok", False),  # too short to be uppercase
    ],
)
def test_is_section_header(line: str, expected: bool) -> None:
    assert _is_section_header(line) is expected


def test_parse_document_dispatch_pdf_docx(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        parsing_mod,
        "parse_pdf",
        lambda p: (
            calls.append("pdf") or parsing_mod.ParsedDocument(text="", metadata={}, sections=[])
        ),
    )
    monkeypatch.setattr(
        parsing_mod,
        "parse_docx",
        lambda p: (
            calls.append("docx") or parsing_mod.ParsedDocument(text="", metadata={}, sections=[])
        ),
    )
    pdf = tmp_path / "a.pdf"
    docx = tmp_path / "a.docx"
    pdf.write_bytes(b"%PDF")
    docx.write_bytes(b"PK")
    parsing_mod.parse_document(pdf)
    parsing_mod.parse_document(docx)
    assert calls == ["pdf", "docx"]


def test_text_and_markdown_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "x.txt"
    path.write_text("x", encoding="utf-8")

    def _boom(*_a: object, **_k: object) -> bytes:
        raise OSError("disk error")

    monkeypatch.setattr(Path, "read_bytes", _boom)
    with pytest.raises(ParseError, match="text file"):
        parse_text(path)
    with pytest.raises(ParseError, match="Markdown"):
        parse_markdown(path)


# ---------------- chunking ----------------


def test_split_text_word_boundary_and_no_space() -> None:
    spaced = _split_text("palavra " * 40, chunk_size=50, chunk_overlap=10)
    assert spaced
    no_space = _split_text("a" * 200, chunk_size=50, chunk_overlap=10)
    assert no_space and all(len(c.text) <= 50 for c in no_space)


# ---------------- snapshot ----------------


def test_snapshot_paths_and_missing(tmp_path: Path) -> None:
    snap = Snapshot(data_dir=tmp_path / "data")
    assert snap.get_snapshot_path(document_id=1, version_no=1) is None  # type: ignore[attr-defined]
    assert snap.delete_snapshot(document_id=1, version_no=1) is False
    assert snap.list_snapshots(document_id=1) == []

    source = tmp_path / "doc.md"
    source.write_text("conteúdo", encoding="utf-8")
    snap.create_snapshot(source, document_id=1, version_no=1)
    listed = snap.list_snapshots(document_id=1)
    assert listed and listed[0][0] == 1 and listed[0][1]
    found = snap.get_snapshot_path(document_id=1, version_no=1)  # type: ignore[attr-defined]
    assert found is not None and Path(str(found)).exists()
    assert snap.delete_snapshot(document_id=1, version_no=1) is True


# ---------------- alignment ----------------


def test_metadata_section_variants() -> None:
    from palimpsesto.temporal.align import _is_metadata_section

    assert _is_metadata_section("Versão 2", "", None) is True
    assert _is_metadata_section("# Autor", "Autor", None) is True  # heading stripped
    assert _is_metadata_section("Conteúdo", "texto real do artigo", None) is False
    assert _is_metadata_section("CUSTOM", "corpo", [r"^custom$"]) is True


def test_mean_embedding_mismatched_and_empty() -> None:
    from palimpsesto.temporal.align import _mean_embedding

    assert _mean_embedding([None, None]) is None
    assert _mean_embedding([[1.0, 0.0], [1.0]]) == [1.0, 0.0]  # mismatched dims skipped


# ---------------- NLI ----------------


def test_split_sentences_hard_wrap() -> None:
    parts = split_sentences("a" * 200, max_chars=50)
    assert parts and all(len(p) <= 50 for p in parts)


@pytest.mark.asyncio
async def test_classify_pair_unexpected_error_is_unavailable() -> None:
    class _Boom:
        model = "m"

        async def generate(self, **_kwargs: Any) -> Any:
            raise ValueError("boom")

    result = await OllamaNLIClassifier(client=_Boom()).predict("a", "b")  # type: ignore[arg-type]
    assert result.nli_status == "unavailable"


@pytest.mark.asyncio
async def test_nli_cache_fifo_eviction() -> None:
    from palimpsesto.llm import nli as nli_mod

    class _Client:
        model = "m"

        async def generate(self, **_kwargs: Any) -> Any:
            from palimpsesto.llm.client import LLMResponse

            return LLMResponse(text='{"label": "neutral", "score": 0.5}', model="m")

    clf = OllamaNLIClassifier(client=_Client())  # type: ignore[arg-type]
    clf._cache = {
        (f"k{i}", "p", "h"): NLIResult(label="neutral", score=0.0)
        for i in range(nli_mod._CACHE_MAXSIZE)
    }
    await clf.predict("novo", "par")
    assert len(clf._cache) == nli_mod._CACHE_MAXSIZE  # evicted one, added one


# ---------------- session helpers ----------------


def test_principal_tenant_resolution() -> None:
    from starlette.requests import Request

    from palimpsesto.config import settings
    from palimpsesto.db.session import _principal_tenant

    request = Request({"type": "http", "headers": [], "method": "GET", "path": "/"})
    request.state.principal = None
    assert _principal_tenant(request) == settings.default_tenant
    request.state.principal = SimpleNamespace(tenant_id="tenant-z")
    assert _principal_tenant(request) == "tenant-z"


def test_get_sync_engine_url_conversion() -> None:
    from palimpsesto.db.session import get_sync_engine

    engine = get_sync_engine("sqlite:///:memory:")
    try:
        assert engine.dialect.name == "sqlite"
    finally:
        engine.dispose()

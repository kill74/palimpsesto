"""Targeted branch/edge tests for modules with partial branches."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimpsesto.ingest.chunking import ChunkingError, chunk_document
from palimpsesto.ingest.parsing import ParsedDocument, ParseError, parse_document
from palimpsesto.ingest.snapshot import Snapshot, SnapshotError


def _parsed(text: str = "a" * 1000) -> ParsedDocument:
    return ParsedDocument(text=text, metadata={}, sections=[])


class TestChunkingBranches:
    def test_rejects_bad_sizes(self) -> None:
        with pytest.raises(ChunkingError):
            chunk_document(_parsed(), chunk_size=0)
        with pytest.raises(ChunkingError):
            chunk_document(_parsed(), chunk_overlap=-1)

    def test_overlap_too_large_is_clamped(self) -> None:
        # overlap >= size is reduced to size//4 (does not raise)
        chunks = chunk_document(_parsed(), chunk_size=100, chunk_overlap=200, strategy="fixed")
        assert chunks

    def test_unknown_strategy_raises(self) -> None:
        with pytest.raises(ChunkingError):
            chunk_document(_parsed(), strategy="nope")


class TestParseDispatch:
    def test_unsupported_suffix(self, tmp_path: Path) -> None:
        path = tmp_path / "x.xyz"
        path.write_text("x", encoding="utf-8")
        with pytest.raises(ParseError, match="Unsupported"):
            parse_document(path)


class TestSnapshotBranches:
    def test_missing_source_raises(self, tmp_path: Path) -> None:
        snap = Snapshot(data_dir=tmp_path / "data")
        with pytest.raises(SnapshotError):
            snap.create_snapshot(tmp_path / "missing.md", document_id=1, version_no=1)

    def test_snapshot_roundtrip(self, tmp_path: Path) -> None:
        source = tmp_path / "doc.md"
        source.write_text("conteúdo", encoding="utf-8")
        snap = Snapshot(data_dir=tmp_path / "data")
        digest, path = snap.create_snapshot(source, document_id=1, version_no=2)
        assert digest and Path(path).exists()


class TestNliSplitBranches:
    def test_split_long_both_sides(self) -> None:
        from palimpsesto.llm.nli import split_sentences

        text = "Frase curta. " * 200
        parts = split_sentences(text, max_chars=80)
        assert len(parts) > 1
        assert all(len(p) <= 80 for p in parts)

    def test_split_empty(self) -> None:
        from palimpsesto.llm.nli import split_sentences

        assert split_sentences("   ") == []


class TestAlignEmpty:
    def test_both_empty(self) -> None:
        from palimpsesto.temporal.align import align_sections, align_sections_with_meta

        assert align_sections([], []) == []
        assert align_sections_with_meta([], []).method == "structural"

    def test_one_side_empty(self) -> None:
        from palimpsesto.temporal.align import Section, align_sections

        matches = align_sections([Section(title="A", text="x", index=0)], [])
        assert matches and matches[0].status == "removed"

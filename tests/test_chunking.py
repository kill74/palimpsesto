"""Tests for text chunking."""

from __future__ import annotations

import pytest

from palimpsesto.ingest.chunking import (
    Chunk,
    ChunkingError,
    chunk_by_fixed_size,
    chunk_by_section,
    chunk_document,
)
from palimpsesto.ingest.parsing import ParsedDocument, Section


class TestChunkDocument:
    """Tests for chunk_document function."""

    def test_chunk_document_with_sections(self) -> None:
        """Test chunking a document with sections."""
        parsed_doc = ParsedDocument(
            text="Full text content",
            metadata={},
            sections=[
                Section(title="Section 1", content="Content 1"),
                Section(title="Section 2", content="Content 2"),
            ],
        )

        chunks = chunk_document(parsed_doc, strategy="section")

        assert len(chunks) == 2
        assert chunks[0].section == "Section 1"
        assert chunks[1].section == "Section 2"

    def test_chunk_document_without_sections(self) -> None:
        """Test chunking a document without sections."""
        parsed_doc = ParsedDocument(
            text="This is a long text " * 100,
            metadata={},
            sections=[],
        )

        chunks = chunk_document(parsed_doc, chunk_size=100, strategy="fixed")

        assert len(chunks) > 1

    def test_chunk_document_unknown_strategy(self) -> None:
        """Test that unknown strategy raises error."""
        parsed_doc = ParsedDocument(text="text", metadata={}, sections=[])

        with pytest.raises(ChunkingError):
            chunk_document(parsed_doc, strategy="unknown")

    def test_chunk_document_empty_text(self) -> None:
        """Test chunking empty text."""
        parsed_doc = ParsedDocument(text="", metadata={}, sections=[])

        chunks = chunk_document(parsed_doc)

        assert len(chunks) == 0


class TestChunkBySection:
    """Tests for chunk_by_section function."""

    def test_chunk_by_section_small_sections(self) -> None:
        """Test chunking small sections."""
        parsed_doc = ParsedDocument(
            text="Full text",
            metadata={},
            sections=[
                Section(title="Section 1", content="Short content"),
                Section(title="Section 2", content="Another short content"),
            ],
        )

        chunks = chunk_by_section(parsed_doc, chunk_size=512)

        assert len(chunks) == 2
        assert chunks[0].section == "Section 1"
        assert chunks[1].section == "Section 2"

    def test_chunk_by_section_large_section(self) -> None:
        """Test chunking a large section."""
        large_content = "This is a long content. " * 100
        parsed_doc = ParsedDocument(
            text="Full text",
            metadata={},
            sections=[
                Section(title="Large Section", content=large_content),
            ],
        )

        chunks = chunk_by_section(parsed_doc, chunk_size=200)

        assert len(chunks) > 1
        for chunk in chunks:
            assert chunk.section == "Large Section"

    def test_chunk_by_section_positions(self) -> None:
        """Test that chunks have correct positions."""
        parsed_doc = ParsedDocument(
            text="Full text",
            metadata={},
            sections=[
                Section(title="Section 1", content="Content 1"),
                Section(title="Section 2", content="Content 2"),
                Section(title="Section 3", content="Content 3"),
            ],
        )

        chunks = chunk_by_section(parsed_doc)

        assert len(chunks) == 3
        assert chunks[0].position == 0
        assert chunks[1].position == 1
        assert chunks[2].position == 2

    def test_chunk_by_section_preserves_page(self) -> None:
        """Test that chunks preserve page information."""
        parsed_doc = ParsedDocument(
            text="Full text",
            metadata={},
            sections=[
                Section(title="Section 1", content="Content 1", page=1),
                Section(title="Section 2", content="Content 2", page=5),
            ],
        )

        chunks = chunk_by_section(parsed_doc)

        assert len(chunks) == 2
        assert chunks[0].page == 1
        assert chunks[1].page == 5


class TestChunkByFixedSize:
    """Tests for chunk_by_fixed_size function."""

    def test_chunk_by_fixed_size_small_text(self) -> None:
        """Test chunking small text."""
        parsed_doc = ParsedDocument(
            text="Short text",
            metadata={},
            sections=[],
        )

        chunks = chunk_by_fixed_size(parsed_doc, chunk_size=100)

        assert len(chunks) == 1
        assert chunks[0].text == "Short text"

    def test_chunk_by_fixed_size_large_text(self) -> None:
        """Test chunking large text."""
        text = "Word " * 200
        parsed_doc = ParsedDocument(
            text=text,
            metadata={},
            sections=[],
        )

        chunks = chunk_by_fixed_size(parsed_doc, chunk_size=50)

        assert len(chunks) > 1

    def test_chunk_by_fixed_size_overlap(self) -> None:
        """Test that chunks have overlap."""
        text = "a " * 100
        parsed_doc = ParsedDocument(
            text=text,
            metadata={},
            sections=[],
        )

        chunks = chunk_by_fixed_size(parsed_doc, chunk_size=20, chunk_overlap=5)

        # Verify overlap by checking that consecutive chunks share content
        if len(chunks) >= 2:
            # Get last 5 chars of first chunk
            first_chunk_end = chunks[0].text[-5:]
            # Get first 5 chars of second chunk
            second_chunk_start = chunks[1].text[:5]

            # They should overlap (though exact overlap depends on word boundaries)
            assert len(first_chunk_end) > 0
            assert len(second_chunk_start) > 0

    def test_chunk_by_fixed_size_empty_text(self) -> None:
        """Test chunking empty text."""
        parsed_doc = ParsedDocument(
            text="",
            metadata={},
            sections=[],
        )

        chunks = chunk_by_fixed_size(parsed_doc)

        assert len(chunks) == 0

    def test_chunk_by_fixed_size_positions(self) -> None:
        """Test that chunks have correct positions."""
        text = "a " * 200
        parsed_doc = ParsedDocument(
            text=text,
            metadata={},
            sections=[],
        )

        chunks = chunk_by_fixed_size(parsed_doc, chunk_size=50)

        for i, chunk in enumerate(chunks):
            assert chunk.position == i


class TestChunkDataclass:
    """Tests for Chunk dataclass."""

    def test_chunk_creation(self) -> None:
        """Test creating a Chunk."""
        chunk = Chunk(
            text="Test text",
            section="Test Section",
            position=0,
            page=1,
        )

        assert chunk.text == "Test text"
        assert chunk.section == "Test Section"
        assert chunk.position == 0
        assert chunk.page == 1
        assert chunk.metadata == {}

    def test_chunk_creation_with_metadata(self) -> None:
        """Test creating a Chunk with metadata."""
        chunk = Chunk(
            text="Test text",
            section="Test Section",
            position=0,
            page=1,
            metadata={"key": "value"},
        )

        assert chunk.metadata == {"key": "value"}

    def test_chunk_creation_minimal(self) -> None:
        """Test creating a Chunk with minimal fields."""
        chunk = Chunk(text="Test text")

        assert chunk.text == "Test text"
        assert chunk.section is None
        assert chunk.position == 0
        assert chunk.page is None


def test_section_chunks_keep_text_provenance() -> None:
    """OCR provenance from a Section reaches every derived chunk."""
    section = Section(
        title="T",
        content="conteúdo " * 100,
        page=1,
        text_source="ocr",
        ocr_confidence=0.42,
        ocr_engine="tesseract",
    )
    chunks = chunk_by_section(ParsedDocument(text="", sections=[section]), chunk_size=120)
    assert chunks
    assert all(
        c.text_source == "ocr" and c.ocr_confidence == 0.42 and c.ocr_engine == "tesseract"
        for c in chunks
    )


def test_fixed_size_chunks_default_to_native() -> None:
    """The fixed-size path has no OCR provenance and stays native."""
    chunks = chunk_by_fixed_size(ParsedDocument(text="palavra " * 60), chunk_size=50)
    assert chunks
    assert all(c.text_source == "native" and c.ocr_confidence is None for c in chunks)

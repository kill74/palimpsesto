"""Text chunking strategies for document indexing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from palimpsesto.ingest.parsing import ParsedDocument


@dataclass
class Chunk:
    """A text chunk extracted from a document."""

    text: str
    section: str | None = None
    position: int = 0
    page: int | None = None
    text_source: str = "native"
    ocr_confidence: float | None = None
    ocr_engine: str | None = None
    metadata: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        """Default `metadata` to an empty dict."""
        if self.metadata is None:
            self.metadata = {}


class ChunkingError(Exception):
    """Error during chunking."""


def chunk_document(
    parsed_doc: ParsedDocument,
    chunk_size: int = 512,
    chunk_overlap: int = 64,
    strategy: str = "section",
) -> list[Chunk]:
    """Chunk a parsed document into smaller pieces.

    Args:
        parsed_doc: Parsed document to chunk.
        chunk_size: Maximum size of each chunk in characters.
        chunk_overlap: Overlap between chunks in characters.
        strategy: Chunking strategy - 'section' or 'fixed'.

    Returns:
        List of chunks.

    Raises:
        ChunkingError: If chunking fails.
    """
    if chunk_size <= 0:
        raise ChunkingError(f"chunk_size must be positive, got {chunk_size}")
    if chunk_overlap < 0:
        raise ChunkingError(f"chunk_overlap must be non-negative, got {chunk_overlap}")
    if chunk_overlap >= chunk_size:
        chunk_overlap = chunk_size // 4

    if strategy == "section":
        return chunk_by_section(parsed_doc, chunk_size, chunk_overlap)
    if strategy == "fixed":
        return chunk_by_fixed_size(parsed_doc, chunk_size, chunk_overlap)
    raise ChunkingError(f"Unknown chunking strategy: {strategy}")


def chunk_by_section(
    parsed_doc: ParsedDocument,
    chunk_size: int = 512,
    chunk_overlap: int = 64,
) -> list[Chunk]:
    """Chunk document by sections, splitting large sections if needed.

    Args:
        parsed_doc: Parsed document to chunk.
        chunk_size: Maximum size of each chunk in characters.
        chunk_overlap: Overlap between chunks in characters.

    Returns:
        List of chunks.
    """
    chunks: list[Chunk] = []
    position = 0

    # If no sections, chunk the entire text
    if not parsed_doc.sections:
        return chunk_by_fixed_size(parsed_doc, chunk_size, chunk_overlap)

    for section in parsed_doc.sections:
        section_text = f"{section.title}\n{section.content}"

        # If section is small enough, keep as single chunk
        if len(section_text) <= chunk_size:
            chunks.append(
                Chunk(
                    text=section_text,
                    section=section.title,
                    position=position,
                    page=section.page,
                    text_source=section.text_source,
                    ocr_confidence=section.ocr_confidence,
                    ocr_engine=section.ocr_engine,
                )
            )
            position += 1
        else:
            # Split large section into multiple chunks
            sub_chunks = _split_text(
                section_text,
                chunk_size,
                chunk_overlap,
                section=section.title,
                page=section.page,
                start_position=position,
            )
            for sub_chunk in sub_chunks:
                sub_chunk.text_source = section.text_source
                sub_chunk.ocr_confidence = section.ocr_confidence
                sub_chunk.ocr_engine = section.ocr_engine
            chunks.extend(sub_chunks)
            position += len(sub_chunks)

    return chunks


def chunk_by_fixed_size(
    parsed_doc: ParsedDocument,
    chunk_size: int = 512,
    chunk_overlap: int = 64,
) -> list[Chunk]:
    """Chunk document by fixed size with overlap.

    Args:
        parsed_doc: Parsed document to chunk.
        chunk_size: Maximum size of each chunk in characters.
        chunk_overlap: Overlap between chunks in characters.

    Returns:
        List of chunks.
    """
    chunks: list[Chunk] = []
    position = 0
    text = parsed_doc.text

    if not text:
        return chunks

    # Guard against infinite loop when overlap >= chunk_size
    if chunk_overlap >= chunk_size:
        chunk_overlap = max(0, chunk_size // 4)

    start = 0
    while start < len(text):
        end = start + chunk_size

        # Try to break at word boundary
        if end < len(text):
            # Look for last space in the last 50 characters
            last_space = text.rfind(" ", max(start, end - 50), end)
            if last_space > start:
                end = last_space

        chunk_text = text[start:end].strip()
        if chunk_text:
            chunks.append(
                Chunk(
                    text=chunk_text,
                    section=None,
                    position=position,
                )
            )
            position += 1

        # Move start by chunk_size - overlap
        start += chunk_size - chunk_overlap

    return chunks


def _split_text(
    text: str,
    chunk_size: int,
    chunk_overlap: int,
    section: str | None = None,
    page: int | None = None,
    start_position: int = 0,
) -> list[Chunk]:
    """Split text into chunks with overlap.

    Args:
        text: Text to split.
        chunk_size: Maximum size of each chunk.
        chunk_overlap: Overlap between chunks.
        section: Section title for metadata.
        page: Page number for metadata.
        start_position: Starting position counter.

    Returns:
        List of chunks.
    """
    chunks: list[Chunk] = []
    position = start_position
    start = 0

    # Guard against infinite loop when overlap >= chunk_size
    if chunk_overlap >= chunk_size:
        chunk_overlap = max(0, chunk_size // 4)

    while start < len(text):
        end = start + chunk_size

        # Try to break at word boundary
        if end < len(text):
            last_space = text.rfind(" ", max(start, end - 50), end)
            if last_space > start:
                end = last_space

        chunk_text = text[start:end].strip()
        if chunk_text:
            chunks.append(
                Chunk(
                    text=chunk_text,
                    section=section,
                    position=position,
                    page=page,
                )
            )
            position += 1

        start += chunk_size - chunk_overlap

    return chunks

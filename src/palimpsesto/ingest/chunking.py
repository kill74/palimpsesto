"""Split parsed documents into indexable chunks, preserving provenance.

Two strategies exist because parsers vary in structural fidelity:

* ``section`` (default) keeps each parsed section whole when it fits and
  splits only oversized sections, so a chunk keeps its heading context and
  its page / OCR provenance.
* ``fixed`` ignores structure and strides over the full text, which is the
  fallback when a document yielded no sections at all.

Invariants callers rely on:

* ``position`` is a dense, monotonically increasing counter per document
  (assigned in emission order), used as the chunk ordering key downstream.
* Chunk text is stripped and whitespace-only slices are dropped entirely,
  so no empty chunk ever reaches embedding/indexing.
* Overlap can never stall progress: ``chunk_overlap >= chunk_size`` is
  silently clamped to ``chunk_size // 4`` (in every splitting path), which
  keeps the stride ``chunk_size - chunk_overlap`` strictly positive. An
  invalid configuration therefore degrades to less overlap instead of
  looping forever or failing an otherwise ingestible document.
* Word-boundary trimming only looks back 50 characters from the nominal
  end; with no space there, the cut is hard and may split a word. The
  next window starts at ``trimmed_end - chunk_overlap`` (never before
  ``start + 1``), so trimming can never leave an uncovered gap between
  consecutive chunks — with a fixed stride, an overlap smaller than the
  trim silently dropped up to ~49 characters per boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from palimpsesto.ingest.parsing import ParsedDocument


@dataclass
class Chunk:
    """One indexable slice of a document, with its source provenance.

    ``section``/``page`` locate the slice in the source; ``text_source``
    (``"native"`` or ``"ocr"``) plus ``ocr_confidence``/``ocr_engine`` record
    how the underlying text was produced, so OCR-derived chunks stay
    distinguishable from native-text chunks after ingestion. ``metadata``
    is a free-form bag that defaults to an empty dict (never ``None`` or a
    shared mutable default) for downstream enrichment.
    """

    text: str
    section: str | None = None
    position: int = 0
    page: int | None = None
    text_source: str = "native"
    ocr_confidence: float | None = None
    ocr_engine: str | None = None
    metadata: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        """Replace a ``None`` ``metadata`` with a fresh empty dict."""
        if self.metadata is None:
            self.metadata = {}


class ChunkingError(Exception):
    """Chunking configuration is invalid (non-positive size, negative overlap)."""


def chunk_document(
    parsed_doc: ParsedDocument,
    chunk_size: int = 512,
    chunk_overlap: int = 64,
    strategy: str = "section",
) -> list[Chunk]:
    """Chunk a parsed document into smaller pieces for embedding/indexing.

    This is the validated entry point: direct callers of the strategy
    helpers below bypass the size/overlap checks enforced here.

    Args:
        parsed_doc: Parsed document to chunk. Its ``sections`` drive the
            ``"section"`` strategy; its flat ``text`` drives ``"fixed"``.
        chunk_size: Maximum chunk size in characters. Must be positive.
        chunk_overlap: Characters repeated between consecutive chunks, so
            a fact split across a boundary still appears whole in at least
            one chunk. Must be non-negative; a value ``>= chunk_size`` is
            not an error but is clamped to ``chunk_size // 4`` so the
            stride stays positive and chunking always terminates.
        strategy: ``"section"`` (structure-aware, default) or ``"fixed"``
            (blind stride over the full text).

    Returns:
        Chunks in document order, with dense ``position`` counters starting
        at 0. An empty document yields an empty list. Pure computation:
        no IO, no mutation of ``parsed_doc``.

    Raises:
        ChunkingError: If ``chunk_size`` is not positive, ``chunk_overlap``
            is negative, or ``strategy`` is neither known value.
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
    """Chunk by section, keeping fitting sections whole and splitting large ones.

    Each section's chunk text is the title line followed by the content, so the heading is
    part of the indexed text itself, not only metadata. Sections that fit
    in ``chunk_size`` become a single chunk carrying the section's page and
    OCR provenance; oversized sections are split by :func:`_split_text`
    and then stamped with that provenance. A document whose parser produced
    no sections at all falls back to fixed-size chunking of the flat text
    (with the provenance loss that implies -- see :func:`chunk_by_fixed_size`).

    Args:
        parsed_doc: Parsed document to chunk.
        chunk_size: Maximum size per chunk in characters. Assumed positive
            (validated by :func:`chunk_document`, not re-checked here).
        chunk_overlap: Overlap in characters between sub-chunks of a split
            section; irrelevant for sections kept whole. Values
            ``>= chunk_size`` are clamped inside :func:`_split_text`.

    Returns:
        Chunks in section order with dense ``position`` counters.
    """
    chunks: list[Chunk] = []
    position = 0

    # No structure to preserve: the flat text is all there is to stride over.
    if not parsed_doc.sections:
        return chunk_by_fixed_size(parsed_doc, chunk_size, chunk_overlap)

    for section in parsed_doc.sections:
        section_text = f"{section.title}\n{section.content}"
        if not section_text.strip():
            continue  # never emit whitespace-only chunks

        if len(section_text) <= chunk_size:
            chunks.append(
                Chunk(
                    text=section_text.strip(),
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
            sub_chunks = _split_text(
                section_text,
                chunk_size,
                chunk_overlap,
                section=section.title,
                page=section.page,
                start_position=position,
            )
            # _split_text knows section/page but not provenance; stamp it here
            # so split chunks stay as attributable as whole-section chunks.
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
    """Stride over the flat text in fixed-size windows with overlap.

    Args:
        parsed_doc: Parsed document; only its flat ``text`` is used here --
            section structure is ignored by design. Note the chunks this
            creates carry no section, page, or OCR provenance (defaults:
            ``section=None``, ``page=None``, ``text_source="native"``), even
            when the document's sections have some.
        chunk_size: Window size in characters. Assumed positive (validated
            by :func:`chunk_document`, not re-checked here).
        chunk_overlap: Characters repeated between consecutive windows.
            Values ``>= chunk_size`` are clamped to ``chunk_size // 4`` so
            the stride always advances and the loop terminates.

    Returns:
        Stripped, non-empty chunks in text order with dense ``position``
        counters; an empty document text yields an empty list.
    """
    chunks: list[Chunk] = []
    position = 0
    text = parsed_doc.text

    if not text:
        return chunks

    # Overlap >= window would make the stride <= 0 and loop forever; clamp
    # rather than fail, mirroring chunk_document's policy for direct callers.
    if chunk_overlap >= chunk_size:
        chunk_overlap = max(0, chunk_size // 4)

    start = 0
    while start < len(text):
        end = start + chunk_size

        # Prefer a word-boundary cut: search backwards only 50 chars so a
        # pathological unbroken token cannot rewind the window arbitrarily.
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

        # Advance from the (possibly trimmed) end so the next window
        # overlaps this chunk by chunk_overlap and no span is skipped;
        # the max() guarantees progress even when the trim cut the
        # window shorter than the overlap.
        start = max(start + 1, end - chunk_overlap)

    return chunks


def _split_text(
    text: str,
    chunk_size: int,
    chunk_overlap: int,
    section: str | None = None,
    page: int | None = None,
    start_position: int = 0,
) -> list[Chunk]:
    """Split one oversized section's text into overlapping chunks.

    Exists so ``chunk_by_section`` can reuse the fixed-stride logic for a
    single section while numbering continuations after earlier sections.
    Provenance (``text_source``/OCR fields) is deliberately not handled
    here: the caller stamps it onto the returned chunks, keeping this
    helper a pure text operation.

    Args:
        text: Section text (heading line included) to split.
        chunk_size: Window size in characters; assumed positive. Values of
            ``chunk_overlap >= chunk_size`` are clamped to
            ``chunk_size // 4`` so the stride stays positive (the same
            anti-stall safeguard as :func:`chunk_by_fixed_size`, repeated
            because this helper is also reachable with unvalidated input).
        chunk_overlap: Characters repeated between consecutive chunks.
        section: Section title recorded on every sub-chunk.
        page: Page number recorded on every sub-chunk.
        start_position: ``position`` counter value for the first sub-chunk,
            so numbering stays continuous across the whole document.

    Returns:
        Stripped, non-empty chunks numbering from ``start_position``.
    """
    chunks: list[Chunk] = []
    position = start_position
    start = 0

    # Same anti-stall clamp as chunk_by_fixed_size: without it a stride of
    # zero or less would spin on the same window forever.
    if chunk_overlap >= chunk_size:
        chunk_overlap = max(0, chunk_size // 4)

    while start < len(text):
        end = start + chunk_size

        # Word-boundary trim, bounded to the last 50 chars (see fixed path).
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

        start = max(start + 1, end - chunk_overlap)

    return chunks

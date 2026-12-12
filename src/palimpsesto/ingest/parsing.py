"""Parse supported files (PDF, DOCX, Markdown, TXT) into text plus sections.

Every parser returns a ``ParsedDocument``: flat ``text`` for search,
``metadata``, and ``sections`` that carry structure plus *provenance*
(page, ``text_source``, OCR confidence/engine) forward into chunking. That
provenance chain is the point of this module's PDF path: a chunk derived
from OCR must remain distinguishable from native text all the way into the
database, so ``Section`` records where its text came from rather than
letting the distinction evaporate at parse time.

Format notes and failure modes:

* Dispatch is by lower-cased suffix; anything else -- and a missing file --
  raises ``ParseError`` before any content is read. The optional-dependency
  imports (pdfplumber, python-docx) happen lazily inside their parsers, so
  a missing extra raises ``ImportError`` unwrapped, not ``ParseError``.
* PDF is the only format with OCR: when a page has images but no stripped
  native text *and* OCR is enabled in settings, the page is rendered and
  OCRed; an ``OcrError`` there becomes ``ParseError("ocr_failed: ...")``.
  Rendered page images are capped at ``MAX_IMAGE_BYTES`` and OCRed pages at
  ``MAX_PAGES`` per document (both from ``ingest.ocr``) before the engine
  is called / the parse proceeds. Other rendering/engine exceptions are
  not converted here and surface via the PDF parser's blanket
  ``ParseError`` wrap.
* Section detection is heuristic per format (PDF line shapes, DOCX heading
  styles, Markdown ``#`` prefixes). Text before the first heading is kept
  as an untitled section; a headingless document still yields one
  untitled section carrying the first page's provenance (PDF), rather
  than dropping provenance into chunking's fixed-size fallback.
* Resource bounds: PDFs are capped on page count and cumulative
  extracted characters, DOCX packages on total decompressed size, and
  OCR renders on estimated pixel count — compressed/source size alone
  does not bound any of these (zip bombs, giant MediaBoxes).
* Text/Markdown files decode as UTF-8 (BOM tolerated), falling back to
  cp1252 for legacy Portuguese files instead of failing the ingest.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

from palimpsesto.config import settings


@dataclass
class ParsedDocument:
    """Result of parsing one file: flat text, metadata, and sections.

    ``text`` is the join of the format's textual units (pages for PDF,
    paragraphs for DOCX, kept lines for Markdown, the whole file for TXT);
    ``sections`` is the structural view chunking prefers when present.
    """

    text: str
    metadata: dict[str, Any] = field(default_factory=dict)
    sections: list[Section] = field(default_factory=list)


@dataclass
class Section:
    """One headed (or untitled-lead) span of a document, with provenance.

    ``level`` is the heading depth -- only Markdown sets it beyond 1.
    ``text_source``/``ocr_*`` default to native text and are only populated
    by the PDF OCR path; PDF/DOCX sections always carry ``level == 1`` even
    for deeper DOCX heading styles.
    """

    title: str
    content: str
    page: int | None = None
    level: int = 1
    text_source: str = "native"
    ocr_confidence: float | None = None
    ocr_engine: str | None = None


class ParseError(Exception):
    """A checked parsing failure (unsupported/missing file, OCR failure, bad input)."""


# PDF preflight bounds (see module docstring): generous for legitimate
# documents, finite against crafted page/character floods.
_MAX_PDF_PAGES = 20_000
_MAX_OCR_PIXELS = 50_000_000


def _read_text_fallback(file_path: Path) -> tuple[str, str]:
    """Read a text file as UTF-8 (BOM tolerated), falling back to cp1252.

    Legacy Portuguese ``.txt``/``.md`` files are commonly cp1252/Latin-1;
    strict UTF-8 rejected them outright. Uses ``utf-8-sig`` first so a
    BOM does not defeat Markdown heading detection or leak into the
    first chunk, then cp1252 (a superset of Latin-1 for 0x80-0x9F).

    Args:
        file_path: Text file to read.

    Returns:
        ``(content, encoding_used)`` for metadata recording.
    """
    raw = file_path.read_bytes()
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp1252"), "cp1252"
    except UnicodeDecodeError:
        # cp1252 has undefined bytes (0x81 etc.); latin-1 decodes all.
        return raw.decode("latin-1"), "latin-1"


def page_text_with_provenance(
    page: Any, engine: Any | None = None
) -> tuple[str, str, float | None, str | None]:
    """Extract one PDF page's text together with where that text came from.

    Native text wins unconditionally: OCR runs only when the page has
    images, its stripped native text is empty, *and*
    ``settings.ocr_enabled`` is on (``PALIMPSESTO_OCR_ENABLED``, default
    off). That gate is stricter than ``ocr.detect_scanned``'s 20-character
    heuristic -- a single native character suppresses OCR here. The OCR
    branch renders the page at 300 DPI to PNG in memory (no file writes),
    checks the rendered bytes against ``MAX_IMAGE_BYTES`` (from
    ``ingest.ocr``) *before* calling the engine, OCRs it, and reports the
    engine's ``name`` as provenance. The per-document OCR page cap
    (``MAX_PAGES``) lives in :func:`parse_pdf`'s loop; empty OCR output
    is rejected here exactly as in ``ocr_pages``, and the page's
    estimated pixel count at 300 DPI is checked before rendering so a
    giant MediaBox cannot force an unbounded bitmap allocation.

    Args:
        page: A pdfplumber page object (``extract_text``/``images``/
            ``to_image``). Not thread-checked here; the pipeline calls the
            parser via ``asyncio.to_thread``.
        engine: Optional OCR engine (tests). When omitted, the shared
            per-language engine from :func:`_cached_ocr_engine` is used;
            the supplied engine is ignored entirely on the native branch.

    Returns:
        ``(text, text_source, ocr_confidence, ocr_engine)`` where
        ``text_source`` is ``"native"`` (confidence/engine ``None``) or
        ``"ocr"`` (confidence float, engine name string).

    Raises:
        ParseError: If the OCR branch raises ``OcrError`` (including an
            unavailable engine or a rendered page image larger than
            ``MAX_IMAGE_BYTES``), re-raised as ``ocr_failed: ...`` so a
            scanned page never degrades silently into empty native text.
            Non-``OcrError`` failures (rendering, subprocess timeout,
            undecodable image) propagate unwrapped from this function.
        OcrError: Raised inside the OCR branch (oversized rendered page
            image, engine failure) and caught immediately, converted to
            the ``ParseError`` above; it never propagates out of this
            function as-is.
    """
    text = page.extract_text() or ""
    if text.strip() or not page.images or not settings.ocr_enabled:
        return text, "native", None, None
    from palimpsesto.ingest.ocr import MAX_IMAGE_BYTES, OcrError

    try:
        engine = engine or _cached_ocr_engine(settings.ocr_lang)
        # Bound the bitmap BEFORE rendering: pixels scale with page area
        # at 300 DPI, and the encoded-size cap below only runs after the
        # full raster already exists in memory.
        width = getattr(page, "width", None)
        height = getattr(page, "height", None)
        if isinstance(width, (int, float)) and isinstance(height, (int, float)):
            pixels = (width / 72 * 300) * (height / 72 * 300)
            if not math.isfinite(pixels) or pixels > _MAX_OCR_PIXELS:
                raise OcrError("page image too large")
        image = page.to_image(resolution=300).original
        buffer = BytesIO()
        try:
            image.save(buffer, format="PNG")
        finally:
            close = getattr(image, "close", None)
            if callable(close):
                close()
        image_bytes = buffer.getvalue()
        if len(image_bytes) > MAX_IMAGE_BYTES:
            raise OcrError("page image too large")
        ocr_text, confidence = engine.image_to_text(image_bytes)
        if not ocr_text.strip():
            raise OcrError("empty text")
    except OcrError as exc:
        raise ParseError(f"ocr_failed: {exc}") from exc
    return ocr_text, "ocr", confidence, engine.name


# One Tesseract engine per language per process: constructing it spawns a
# `tesseract --version` subprocess, so rebuilding it for every scanned page
# (the previous behavior) multiplied that cost across the whole document.
# Never evicted: engines are stateless wrappers around the binary, so the
# cache grows only with the number of distinct configured languages.
_OCR_ENGINE_CACHE: dict[str, Any] = {}


def _cached_ocr_engine(lang: str) -> Any:
    """Return the shared OCR engine for ``lang``, building it on first use.

    Args:
        lang: Tesseract language code; each language gets its own entry.

    Returns:
        The cached engine, constructing (and thereby probing the
        tesseract binary) on first request for that language.

    Notes:
        Construction failures are not cached -- the exception propagates
        before assignment, so the next scanned page retries the probe.
        The check-then-build sequence is not locked, so concurrent first
        uses in worker threads may build twice and keep one instance;
        that costs an extra version probe, never correctness.
    """
    cached = _OCR_ENGINE_CACHE.get(lang)
    if cached is None:
        from palimpsesto.ingest.ocr import TesseractEngine

        cached = TesseractEngine(lang=lang)
        _OCR_ENGINE_CACHE[lang] = cached
    return cached


def parse_document(file_path: Path) -> ParsedDocument:
    """Parse a document by dispatching on its lower-cased file extension.

    Args:
        file_path: Path to an existing ``.pdf``, ``.docx``, ``.md``,
            ``.txt`` or ``.text`` file. Read-only: parsing never modifies
            the source (snapshot copying is the pipeline's separate step).

    Returns:
        ``ParsedDocument`` with flat text, format metadata, and sections
        (empty when the format/parser produced none).

    Raises:
        ParseError: If the file does not exist, the suffix is unsupported,
            or the delegated parser fails.
    """
    if not file_path.exists():
        raise ParseError(f"File not found: {file_path}")

    suffix = file_path.suffix.lower()

    if suffix == ".pdf":
        return parse_pdf(file_path)
    if suffix == ".docx":
        return parse_docx(file_path)
    if suffix == ".md":
        return parse_markdown(file_path)
    if suffix in (".txt", ".text"):
        return parse_text(file_path)
    raise ParseError(f"Unsupported file format: {suffix}")


def parse_pdf(file_path: Path) -> ParsedDocument:
    """Parse a PDF into per-page text, metadata, and heuristic sections.

    Pages are processed in order via :func:`page_text_with_provenance`, so
    scanned pages may contribute OCR text when enabled. Section boundaries
    are guessed from line shape alone (see :func:`_is_section_header`): the
    guess can misfire on ordinary short/colon-terminated lines. When a
    section is flushed, its recorded page/provenance are those of the page
    being processed at flush time, not necessarily where the section's
    content started.

    Args:
        file_path: Path to the PDF file.

    Returns:
        ``ParsedDocument`` whose text joins non-empty page texts with blank
        lines, metadata holds ``num_pages`` plus possibly-``None``
        ``title``/``author``, and sections are the flushed heading spans
        (empty if no heading-shaped line ever flushed content).

    Raises:
        ParseError: Wrapping any failure while opening/parsing the PDF,
            including OCR failures already converted by the page helper
            and exceeding the per-document OCR page cap (``MAX_PAGES``
            OCR-sourced pages). A missing pdfplumber install raises
            ``ImportError`` instead (the import sits outside the guarded
            block).
    """
    import pdfplumber

    from palimpsesto.ingest.ocr import MAX_PAGES

    try:
        with pdfplumber.open(file_path) as pdf:
            full_text: list[str] = []
            metadata = {
                "num_pages": len(pdf.pages),
                "title": pdf.metadata.get("Title"),
                "author": pdf.metadata.get("Author"),
            }
            if len(pdf.pages) > _MAX_PDF_PAGES:
                raise ParseError(f"pdf page count {len(pdf.pages)} exceeds limit {_MAX_PDF_PAGES}")
            max_pdf_chars = max(100_000_000, settings.max_ingest_bytes * 4)
            total_chars = 0
            sections = []
            current_section = None
            current_content: list[str] = []
            # Page/provenance where the CURRENT section's content started
            # (flushed sections are stamped with their start, not with the
            # page where the next header happened to appear).
            section_page: int | None = None
            section_prov: tuple[str, float | None, str | None] | None = None

            provenance: dict[int, tuple[str, float | None, str | None]] = {}
            ocr_page_count = 0
            for page_num, page in enumerate(pdf.pages, 1):
                text, source, confidence, engine_name = page_text_with_provenance(page)
                provenance[page_num] = (source, confidence, engine_name)
                if source == "ocr":
                    ocr_page_count += 1
                    if ocr_page_count > MAX_PAGES:
                        raise ParseError(f"ocr page cap exceeded ({MAX_PAGES} pages)")
                if text:
                    total_chars += len(text)
                    if total_chars > max_pdf_chars:
                        raise ParseError(
                            f"pdf extracted text exceeds limit ({max_pdf_chars} chars)"
                        )
                    full_text.append(text)

                    # Flush the open section when provenance changes
                    # (native <-> OCR) so no chunk inherits the wrong
                    # page/source stamp from an earlier page.
                    if current_content and section_prov is not None and section_prov[0] != source:
                        sections.append(
                            Section(
                                title=current_section or "",
                                content="\n".join(current_content),
                                page=section_page if section_page is not None else page_num,
                                text_source=section_prov[0],
                                ocr_confidence=section_prov[1],
                                ocr_engine=section_prov[2],
                            )
                        )
                        current_content = []
                        section_page = None
                        section_prov = None

                    # pdfplumber gives lines, not structure: guess headers by line shape.
                    for line in text.split("\n"):
                        line = line.strip()
                        if not line:
                            continue

                        if _is_section_header(line):
                            _flush_page = section_page if section_page is not None else page_num
                            _flush_prov = (
                                section_prov if section_prov is not None else provenance[page_num]
                            )
                            if current_section:
                                sections.append(
                                    Section(
                                        title=current_section,
                                        content="\n".join(current_content),
                                        page=_flush_page,
                                        text_source=_flush_prov[0],
                                        ocr_confidence=_flush_prov[1],
                                        ocr_engine=_flush_prov[2],
                                    )
                                )
                            elif current_content:
                                # Preamble before the first header is content
                                # too; keep it as an untitled leading section
                                # instead of silently discarding it.
                                sections.append(
                                    Section(
                                        title="",
                                        content="\n".join(current_content),
                                        page=_flush_page,
                                        text_source=_flush_prov[0],
                                        ocr_confidence=_flush_prov[1],
                                        ocr_engine=_flush_prov[2],
                                    )
                                )
                            current_section = line
                            current_content = []
                            section_page = page_num
                            section_prov = provenance[page_num]
                        else:
                            if section_page is None:
                                section_page = page_num
                                section_prov = provenance[page_num]
                            elif not current_content and provenance[page_num] != section_prov:
                                # First body line of this section lands on
                                # a later/differently-sourced page than the
                                # heading (heading ended the previous page):
                                # stamp the section with where its content
                                # actually starts, not the heading's page.
                                section_page = page_num
                                section_prov = provenance[page_num]
                            current_content.append(line)

            # Flush the trailing section: no later heading will trigger it.
            # A headingless document must still yield its untitled
            # section (with provenance) instead of sections=[].
            if current_section or current_content:
                _flush_page = section_page if section_page is not None else page_num
                _flush_prov = section_prov if section_prov is not None else provenance[page_num]
                sections.append(
                    Section(
                        title=current_section or "",
                        content="\n".join(current_content),
                        page=_flush_page,
                        text_source=_flush_prov[0],
                        ocr_confidence=_flush_prov[1],
                        ocr_engine=_flush_prov[2],
                    )
                )

            return ParsedDocument(
                text="\n\n".join(full_text),
                metadata=metadata,
                sections=sections,
            )
    except Exception as e:
        raise ParseError(f"Failed to parse PDF: {e}") from e


def parse_docx(file_path: Path) -> ParsedDocument:
    """Parse a DOCX from its body paragraphs and heading styles.

    Body content is walked in document order: paragraphs (a paragraph
    whose style name starts with ``"Heading"``, case-sensitive, opens a
    new section; deeper heading levels still record ``level == 1`` and
    ``page is None``) and tables, whose rows become ``" | "``-joined
    content lines (table cells are legal/financial content and were
    previously dropped silently). Headers/footers, footnotes and text
    boxes are not extracted. The package's total decompressed size is
    capped before python-docx loads it, so a small crafted ``.docx``
    cannot expand into an unbounded XML tree (zip bomb). All DOCX
    provenance is native-text defaults.

    Args:
        file_path: Path to the DOCX file.

    Returns:
        ``ParsedDocument`` joining stripped paragraph texts with blank
        lines (headings included in the flat text), metadata holding
        ``title``/``author`` only when the core properties set them, and
        sections flushed at headings. A document with no headings yields
        ``sections=[]`` even though its text is complete.

    Raises:
        ParseError: Wrapping any failure while opening/parsing the DOCX.
            A missing python-docx install raises ``ImportError`` instead
            (the import sits outside the guarded block).
    """
    from docx import Document as DocxDocument
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        # Decompressed-size preflight from the central directory: the
        # compressed file size (the pipeline's ingest cap) does not
        # bound the XML tree python-docx builds from a crafted package.
        import zipfile

        with zipfile.ZipFile(file_path) as zf:
            decompressed = sum(info.file_size for info in zf.infolist())
        decompressed_limit = max(settings.max_ingest_bytes * 4, 64 * 1024 * 1024)
        if decompressed > decompressed_limit:
            raise ParseError(
                f"docx decompressed size {decompressed} exceeds limit {decompressed_limit}"
            )
        doc = DocxDocument(str(file_path))

        full_text: list[str] = []
        metadata: dict[str, Any] = {}
        sections = []
        current_section = None
        current_content: list[str] = []

        # Extract metadata
        if doc.core_properties.title:
            metadata["title"] = doc.core_properties.title
        if doc.core_properties.author:
            metadata["author"] = doc.core_properties.author

        # Document-order units: (text, is_heading). Tables contribute
        # one " | "-joined content line per row; they never open sections.
        units: list[tuple[str, bool]] = []
        body = doc.element.body
        if body is not None:
            for child in body.iterchildren():
                if child.tag.endswith("}p"):
                    para = Paragraph(child, doc)
                    units.append(
                        (
                            para.text.strip(),
                            bool(para.style and para.style.name.startswith("Heading")),
                        )
                    )
                elif child.tag.endswith("}tbl"):
                    table = Table(child, doc)

                    def _cell_text(cell: Any) -> str:
                        """Cell text including nested-table rows, recursively."""
                        parts = [p.text.strip() for p in cell.paragraphs if p.text.strip()]
                        for nested in cell.tables:
                            for nrow in nested.rows:
                                nline = " | ".join(
                                    t for t in (_cell_text(c) for c in nrow.cells) if t
                                )
                                if nline:
                                    parts.append(nline)
                        return " ".join(parts)

                    for row in table.rows:
                        line = " | ".join(c for c in (_cell_text(c) for c in row.cells) if c)
                        if line:
                            units.append((line, False))

        for text, is_heading in units:
            if not text:
                continue

            full_text.append(text)

            # Check if this is a heading
            if is_heading:
                if current_section:
                    sections.append(
                        Section(
                            title=current_section,
                            content="\n".join(current_content),
                        )
                    )
                elif current_content:
                    sections.append(Section(title="", content="\n".join(current_content)))
                current_section = text
                current_content = []
            else:
                current_content.append(text)

        # Flush the trailing section: no later heading will trigger it.
        if current_section:
            sections.append(
                Section(
                    title=current_section,
                    content="\n".join(current_content),
                )
            )

        return ParsedDocument(
            text="\n\n".join(full_text),
            metadata=metadata,
            sections=sections,
        )
    except Exception as e:
        raise ParseError(f"Failed to parse DOCX: {e}") from e


def parse_markdown(file_path: Path) -> ParsedDocument:
    """Parse Markdown by recognising ``# ``/``## ``/``### `` prefix lines.

    Only those three prefix forms at line start count as headings (no
    ``####``, no indented headings, no closing-hash stripping); every other
    non-blank line is content, kept verbatim (unstripped) in both the flat
    text and its section. This is the only parser that populates
    ``Section.level`` beyond 1.

    Args:
        file_path: Path to the Markdown file, read as UTF-8 (BOM
            tolerated) with cp1252 fallback for legacy files.

    Returns:
        ``ParsedDocument`` with blank-line-joined kept lines/headings,
        metadata recording the detected ``encoding``, and one section
        per heading (plus an untitled leading section when pre-heading
        content is flushed by a heading or at end of file; a headingless
        file yields one untitled section). Lines inside fenced code
        blocks (```` ``` ````/``~~~``) are content, never headings.

    Raises:
        ParseError: Wrapping any read/parse failure.
    """
    try:
        content, encoding = _read_text_fallback(file_path)
        full_text: list[str] = []
        metadata: dict[str, Any] = {"encoding": encoding}
        sections = []
        current_section = None
        current_level = 1
        current_content: list[str] = []
        fence_marker: str | None = None

        for line in content.split("\n"):
            stripped = line.strip()
            fence_match = re.match(r"(`{3,}|~{3,})", stripped)
            marker = fence_match.group(1) if fence_match else None
            if marker is not None and (
                fence_marker is None
                or (marker[0] == fence_marker[0] and len(marker) >= len(fence_marker))
            ):
                # Only a fence of the same character and at least the
                # opening run length closes the block: ``` inside a
                # ```` block is code content, not a closer.
                fence_marker = None if fence_marker is not None else marker
                if stripped:  # pragma: no branch - marker matched on stripped itself
                    current_content.append(line)
                    full_text.append(line)
                continue
            if fence_marker is not None:
                if stripped:
                    current_content.append(line)
                    full_text.append(line)
                continue
            if line.startswith("# "):
                if current_section:
                    sections.append(
                        Section(
                            title=current_section,
                            content="\n".join(current_content),
                            level=current_level,
                        )
                    )
                elif current_content:
                    sections.append(
                        Section(
                            title="",
                            content="\n".join(current_content),
                            level=current_level,
                        )
                    )
                current_section = line[2:].strip()
                current_level = 1
                current_content = []
                full_text.append(current_section)
            elif line.startswith("## "):
                if current_section:
                    sections.append(
                        Section(
                            title=current_section,
                            content="\n".join(current_content),
                            level=current_level,
                        )
                    )
                elif current_content:
                    sections.append(
                        Section(
                            title="",
                            content="\n".join(current_content),
                            level=current_level,
                        )
                    )
                current_section = line[3:].strip()
                current_level = 2
                current_content = []
                full_text.append(current_section)
            elif line.startswith("### "):
                if current_section:
                    sections.append(
                        Section(
                            title=current_section,
                            content="\n".join(current_content),
                            level=current_level,
                        )
                    )
                elif current_content:
                    sections.append(
                        Section(
                            title="",
                            content="\n".join(current_content),
                            level=current_level,
                        )
                    )
                current_section = line[4:].strip()
                current_level = 3
                current_content = []
                full_text.append(current_section)
            else:
                if line.strip():
                    current_content.append(line)
                    full_text.append(line)

        # Flush the trailing section: no later heading will trigger it.
        # Headingless files keep their content as one untitled section.
        if current_section or current_content:
            sections.append(
                Section(
                    title=current_section or "",
                    content="\n".join(current_content),
                    level=current_level,
                )
            )

        return ParsedDocument(
            text="\n\n".join(full_text),
            metadata=metadata,
            sections=sections,
        )
    except Exception as e:
        raise ParseError(f"Failed to parse Markdown: {e}") from e


def parse_text(file_path: Path) -> ParsedDocument:
    """Parse a plain-text file verbatim, with no section structure.

    Args:
        file_path: Path to the text file, read as UTF-8 (BOM tolerated)
            with cp1252 fallback for legacy files. The content is
            returned exactly as decoded -- no stripping or newline
            normalisation.

    Returns:
        ``ParsedDocument`` with the full content, metadata recording
        the detected ``encoding``, and ``sections=[]`` (chunking will
        fall back to fixed-size windows).

    Raises:
        ParseError: Wrapping any read failure.
    """
    try:
        content, encoding = _read_text_fallback(file_path)
        return ParsedDocument(text=content, metadata={"encoding": encoding}, sections=[])
    except Exception as e:
        raise ParseError(f"Failed to parse text file: {e}") from e


def _is_section_header(line: str) -> bool:
    """Guess whether a PDF text line is a section header, by shape alone.

    Rules, in order: lines over 80 chars are never headers (checked first,
    so even an all-caps long line loses); all-uppercase lines longer than
    3 chars are headers; lines starting with a digit followed by a dot
    segment (``"1. ..."``, ``"3.1 ..."``) are headers; short lines ending
    in ``":"`` are headers. False positives are expected -- an ordinary
    short label line like ``"Nota:"`` qualifies -- which is why PDF section
    boundaries from this helper are a retrieval aid, not ground truth.

    Args:
        line: Text line to check (stripped again here, so callers may pass
            raw lines).

    Returns:
        ``True`` if the line matches any header shape above.
    """
    line = line.strip()

    if len(line) > 80:
        return False

    if line.isupper() and len(line) > 3:
        return True

    if len(line) > 2 and line[0].isdigit():
        parts = line.split(".", 2)
        if len(parts) >= 2 and parts[0].isdigit():
            return True

    return bool(line.endswith(":") and len(line) < 50)

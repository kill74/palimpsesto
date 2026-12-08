"""Document parsing for supported formats (PDF, DOCX, Markdown, TXT)."""

from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

from palimpsesto.config import settings


@dataclass
class ParsedDocument:
    """Result of parsing a document."""

    text: str
    metadata: dict[str, Any] = field(default_factory=dict)
    sections: list[Section] = field(default_factory=list)


@dataclass
class Section:
    """A section extracted from a document."""

    title: str
    content: str
    page: int | None = None
    level: int = 1
    text_source: str = "native"
    ocr_confidence: float | None = None
    ocr_engine: str | None = None


class ParseError(Exception):
    """Error during document parsing."""


def page_text_with_provenance(
    page: Any, engine: Any | None = None
) -> tuple[str, str, float | None, str | None]:
    """Extract page text and its provenance (native text, or OCR when enabled).

    OCR only runs for a page with images and no extractable native text, and
    only when `PALIMPSESTO_OCR_ENABLED=true` (default off).

    Args:
        page: pdfplumber page.
        engine: Optional OCR engine (tests); a Tesseract engine is built lazily.

    Returns:
        `(text, text_source, ocr_confidence, ocr_engine)` where `text_source`
        is `native` or `ocr`.

    Raises:
        ParseError: If OCR is attempted and fails (never silently empty text).
    """
    text = page.extract_text() or ""
    if text.strip() or not page.images or not settings.ocr_enabled:
        return text, "native", None, None
    from palimpsesto.ingest.ocr import OcrError, TesseractEngine

    try:
        engine = engine or TesseractEngine(lang=settings.ocr_lang)
        image = page.to_image(resolution=300).original
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        ocr_text, confidence = engine.image_to_text(buffer.getvalue())
    except OcrError as exc:
        raise ParseError(f"ocr_failed: {exc}") from exc
    return ocr_text, "ocr", confidence, engine.name


def parse_document(file_path: Path) -> ParsedDocument:
    """Parse a document based on its file extension.

    Args:
        file_path: Path to the document file.

    Returns:
        ParsedDocument with text content and metadata.

    Raises:
        ParseError: If file format is unsupported or parsing fails.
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
    """Parse a PDF file.

    Args:
        file_path: Path to the PDF file.

    Returns:
        ParsedDocument with extracted text and metadata.

    Raises:
        ParseError: If the file cannot be parsed.
    """
    import pdfplumber

    try:
        with pdfplumber.open(file_path) as pdf:
            full_text: list[str] = []
            metadata = {
                "num_pages": len(pdf.pages),
                "title": pdf.metadata.get("Title"),
                "author": pdf.metadata.get("Author"),
            }
            sections = []
            current_section = None
            current_content: list[str] = []

            provenance: dict[int, tuple[str, float | None, str | None]] = {}
            for page_num, page in enumerate(pdf.pages, 1):
                text, source, confidence, engine_name = page_text_with_provenance(page)
                provenance[page_num] = (source, confidence, engine_name)
                if text:
                    full_text.append(text)

                    # Try to detect section headers (lines that are short and bold)
                    for line in text.split("\n"):
                        line = line.strip()
                        if not line:
                            continue

                        # Simple heuristic: lines that look like section headers
                        if _is_section_header(line):
                            if current_section:
                                sections.append(
                                    Section(
                                        title=current_section,
                                        content="\n".join(current_content),
                                        page=page_num,
                                        text_source=provenance[page_num][0],
                                        ocr_confidence=provenance[page_num][1],
                                        ocr_engine=provenance[page_num][2],
                                    )
                                )
                            current_section = line
                            current_content = []
                        else:
                            current_content.append(line)

            # Don't forget the last section
            if current_section:
                sections.append(
                    Section(
                        title=current_section,
                        content="\n".join(current_content),
                        page=page_num,
                        text_source=provenance[page_num][0],
                        ocr_confidence=provenance[page_num][1],
                        ocr_engine=provenance[page_num][2],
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
    """Parse a DOCX file.

    Args:
        file_path: Path to the DOCX file.

    Returns:
        ParsedDocument with extracted text and metadata.

    Raises:
        ParseError: If the file cannot be parsed.
    """
    from docx import Document as DocxDocument

    try:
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

        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                continue

            full_text.append(text)

            # Check if this is a heading
            if para.style and para.style.name.startswith("Heading"):
                if current_section:
                    sections.append(
                        Section(
                            title=current_section,
                            content="\n".join(current_content),
                        )
                    )
                current_section = text
                current_content = []
            else:
                current_content.append(text)

        # Don't forget the last section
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
    """Parse a Markdown file.

    Args:
        file_path: Path to the Markdown file.

    Returns:
        ParsedDocument with extracted text and sections.

    Raises:
        ParseError: If the file cannot be read.
    """
    try:
        content = file_path.read_text(encoding="utf-8")
        full_text: list[str] = []
        metadata: dict[str, Any] = {}
        sections = []
        current_section = None
        current_level = 1
        current_content: list[str] = []

        for line in content.split("\n"):
            if line.startswith("# "):
                # Level 1 heading
                if current_section:
                    sections.append(
                        Section(
                            title=current_section,
                            content="\n".join(current_content),
                            level=current_level,
                        )
                    )
                current_section = line[2:].strip()
                current_level = 1
                current_content = []
                full_text.append(current_section)
            elif line.startswith("## "):
                # Level 2 heading
                if current_section:
                    sections.append(
                        Section(
                            title=current_section,
                            content="\n".join(current_content),
                            level=current_level,
                        )
                    )
                current_section = line[3:].strip()
                current_level = 2
                current_content = []
                full_text.append(current_section)
            elif line.startswith("### "):
                # Level 3 heading
                if current_section:
                    sections.append(
                        Section(
                            title=current_section,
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

        # Don't forget the last section
        if current_section:
            sections.append(
                Section(
                    title=current_section,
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
    """Parse a plain text file.

    Args:
        file_path: Path to the text file.

    Returns:
        ParsedDocument with extracted text.

    Raises:
        ParseError: If the file cannot be read.
    """
    try:
        content = file_path.read_text(encoding="utf-8")
        return ParsedDocument(text=content, metadata={}, sections=[])
    except Exception as e:
        raise ParseError(f"Failed to parse text file: {e}") from e


def _is_section_header(line: str) -> bool:
    """Simple heuristic to detect section headers in PDF text.

    Args:
        line: Text line to check.

    Returns:
        True if the line looks like a section header.
    """
    # Remove leading/trailing whitespace
    line = line.strip()

    # Very short lines are likely headers
    if len(line) > 80:
        return False

    # Lines that are all uppercase are likely headers
    if line.isupper() and len(line) > 3:
        return True

    # Lines starting with numbered sections like "1.", "2.", "3.1", etc.
    if len(line) > 2 and line[0].isdigit():
        # Check if it's a section number
        parts = line.split(".", 2)
        if len(parts) >= 2 and parts[0].isdigit():
            return True

    # Lines ending with ":" are likely headers
    return bool(line.endswith(":") and len(line) < 50)

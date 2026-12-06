"""Coverage tests for PDF/DOCX parsing (real file formats, no network)."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimpsesto.ingest.parsing import ParseError, parse_docx, parse_pdf


def _minimal_pdf(path: Path, header: str, body: str) -> None:
    """Write a minimal one-page PDF with two text lines (no extra dependency)."""
    content = (
        f"BT /F1 18 Tf 72 720 Td ({header}) Tj ET\nBT /F1 12 Tf 72 700 Td ({body}) Tj ET\n"
    ).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    path.write_bytes(bytes(out))


@pytest.fixture
def pdf_path(tmp_path: Path) -> Path:
    """A real single-page PDF with an uppercase header and a body line."""
    path = tmp_path / "sample.pdf"
    _minimal_pdf(path, "SECTION ONE", "Body text of the section.")
    return path


@pytest.fixture
def docx_path(tmp_path: Path) -> Path:
    """A real DOCX with core properties, a heading and body paragraphs."""
    from docx import Document as DocxDocument

    path = tmp_path / "sample.docx"
    doc = DocxDocument()
    doc.core_properties.title = "Título"
    doc.core_properties.author = "Autor"
    doc.add_heading("Introdução", level=1)
    doc.add_paragraph("Primeiro parágrafo.")
    doc.add_paragraph("Segundo parágrafo.")
    doc.save(str(path))
    return path


def test_parse_pdf_extracts_text_sections_and_metadata(pdf_path: Path) -> None:
    result = parse_pdf(pdf_path)
    assert "SECTION ONE" in result.text
    assert result.metadata["num_pages"] == 1
    assert result.sections, "PDF section detection should find the header"
    assert result.sections[0].title == "SECTION ONE"


def test_parse_pdf_missing_file_raises() -> None:
    with pytest.raises(ParseError, match="Failed to parse PDF"):
        parse_pdf(Path("/nonexistent/missing.pdf"))


def test_parse_docx_extracts_headings_and_metadata(docx_path: Path) -> None:
    result = parse_docx(docx_path)
    assert result.metadata["title"] == "Título"
    assert result.metadata["author"] == "Autor"
    assert any(s.title == "Introdução" for s in result.sections)
    assert "Primeiro parágrafo." in result.text


def test_parse_docx_missing_file_raises() -> None:
    with pytest.raises(ParseError, match="Failed to parse DOCX"):
        parse_docx(Path("/nonexistent/missing.docx"))

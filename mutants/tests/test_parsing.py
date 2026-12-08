"""Tests for document parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimpsesto.ingest.parsing import (
    ParsedDocument,
    ParseError,
    Section,
    parse_document,
    parse_markdown,
    parse_text,
)


class TestParseDocument:
    """Tests for parse_document function."""

    def test_parse_document_markdown(self, tmp_path: Path) -> None:
        """Test parsing a Markdown file."""
        doc_path = tmp_path / "test.md"
        doc_path.write_text("# Title\n\nContent here")

        result = parse_document(doc_path)

        assert isinstance(result, ParsedDocument)
        assert "Content here" in result.text

    def test_parse_document_text(self, tmp_path: Path) -> None:
        """Test parsing a text file."""
        doc_path = tmp_path / "test.txt"
        doc_path.write_text("Plain text content")

        result = parse_document(doc_path)

        assert isinstance(result, ParsedDocument)
        assert result.text == "Plain text content"

    def test_parse_document_unsupported_format(self, tmp_path: Path) -> None:
        """Test that unsupported format raises error."""
        doc_path = tmp_path / "test.xyz"
        doc_path.write_text("Content")

        with pytest.raises(ParseError):
            parse_document(doc_path)

    def test_parse_document_nonexistent_file(self) -> None:
        """Test that nonexistent file raises error."""
        with pytest.raises(ParseError):
            parse_document(Path("/nonexistent/file.md"))


class TestParseMarkdown:
    """Tests for parse_markdown function."""

    def test_parse_markdown_simple(self, tmp_path: Path) -> None:
        """Test parsing simple Markdown."""
        content = """# Title

## Section 1

Content of section 1.

## Section 2

Content of section 2.
"""
        doc_path = tmp_path / "test.md"
        doc_path.write_text(content)

        result = parse_markdown(doc_path)

        assert "Title" in result.text
        assert "Content of section 1" in result.text
        assert "Content of section 2" in result.text

    def test_parse_markdown_sections(self, tmp_path: Path) -> None:
        """Test parsing Markdown with sections."""
        content = """# Title

## Section 1

Content of section 1.

## Section 2

Content of section 2.
"""
        doc_path = tmp_path / "test.md"
        doc_path.write_text(content)

        result = parse_markdown(doc_path)

        assert len(result.sections) >= 2
        assert result.sections[0].title == "Title"
        assert result.sections[1].title == "Section 1"

    def test_parse_markdown_nested_heading_levels(self, tmp_path: Path) -> None:
        """Levels 1-3 each close the previous section with their own level."""
        content = """# Title

Intro.

## Level 2

Body 2.

### Level 3

Body 3.
"""
        doc_path = tmp_path / "nested.md"
        doc_path.write_text(content)

        result = parse_markdown(doc_path)

        by_title = {s.title: s for s in result.sections}
        assert by_title["Title"].level == 1
        assert by_title["Level 2"].level == 2
        assert by_title["Level 2"].content == "Body 2."
        assert by_title["Level 3"].level == 3

    def test_parse_markdown_empty_file(self, tmp_path: Path) -> None:
        """Test parsing empty Markdown file."""
        doc_path = tmp_path / "test.md"
        doc_path.write_text("")

        result = parse_markdown(doc_path)

        assert result.text == ""
        assert len(result.sections) == 0

    def test_parse_markdown_metadata(self, tmp_path: Path) -> None:
        """Test parsing Markdown with metadata."""
        content = """---
title: My Document
author: Test Author
---

# Title

Content.
"""
        doc_path = tmp_path / "test.md"
        doc_path.write_text(content)

        result = parse_markdown(doc_path)

        # Note: Front matter parsing is not implemented in current version
        # This test verifies basic parsing works
        assert "Content" in result.text


class TestParseText:
    """Tests for parse_text function."""

    def test_parse_text_simple(self, tmp_path: Path) -> None:
        """Test parsing simple text file."""
        content = "This is a simple text file.\nWith multiple lines."
        doc_path = tmp_path / "test.txt"
        doc_path.write_text(content)

        result = parse_text(doc_path)

        assert result.text == content

    def test_parse_text_empty_file(self, tmp_path: Path) -> None:
        """Test parsing empty text file."""
        doc_path = tmp_path / "test.txt"
        doc_path.write_text("")

        result = parse_text(doc_path)

        assert result.text == ""

    def test_parse_text_with_unicode(self, tmp_path: Path) -> None:
        """Test parsing text file with Unicode characters."""
        content = "Olá, Mundo! 🌍 Acentuação: çãéíóú"
        doc_path = tmp_path / "test.txt"
        doc_path.write_text(content)

        result = parse_text(doc_path)

        assert result.text == content


class TestParsedDocument:
    """Tests for ParsedDocument dataclass."""

    def test_parsed_document_creation(self) -> None:
        """Test creating a ParsedDocument."""
        doc = ParsedDocument(
            text="Test content",
            metadata={"key": "value"},
            sections=[
                Section(title="Section 1", content="Content 1"),
            ],
        )

        assert doc.text == "Test content"
        assert doc.metadata == {"key": "value"}
        assert len(doc.sections) == 1

    def test_parsed_document_default_values(self) -> None:
        """Test ParsedDocument with default values."""
        doc = ParsedDocument(text="Test content")

        assert doc.text == "Test content"
        assert doc.metadata == {}
        assert doc.sections == []


class TestSection:
    """Tests for Section dataclass."""

    def test_section_creation(self) -> None:
        """Test creating a Section."""
        section = Section(
            title="Test Section",
            content="Test content",
            page=1,
            level=2,
        )

        assert section.title == "Test Section"
        assert section.content == "Test content"
        assert section.page == 1
        assert section.level == 2

    def test_section_default_values(self) -> None:
        """Test Section with default values."""
        section = Section(title="Test Section", content="Test content")

        assert section.title == "Test Section"
        assert section.content == "Test content"
        assert section.page is None
        assert section.level == 1

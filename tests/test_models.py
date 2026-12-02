"""Tests for database models."""

from __future__ import annotations

from datetime import date

from palimpsesto.db.models import (
    Chunk,
    Contradiction,
    ContradictionStatus,
    Document,
    DocumentVersion,
    VersionStatus,
)


class TestDocument:
    """Tests for Document model."""

    def test_document_creation(self) -> None:
        """Test creating a Document."""
        doc = Document(
            title="Test Document",
            source_uri="https://example.com",
        )

        assert doc.title == "Test Document"
        assert doc.source_uri == "https://example.com"
        assert doc.id is None
        assert doc.versions == []

    def test_document_repr(self) -> None:
        """Test Document string representation."""
        doc = Document(
            id=1,
            title="Test Document",
        )

        assert repr(doc) == "<Document(id=1, title='Test Document')>"


class TestDocumentVersion:
    """Tests for DocumentVersion model."""

    def test_version_creation(self) -> None:
        """Test creating a DocumentVersion."""
        version = DocumentVersion(
            document_id=1,
            version_no=1,
            content_hash="abc123",
            valid_from=date(2023, 1, 1),
            valid_to=date(2024, 8, 31),
            status=VersionStatus.VIGENTE,
        )

        assert version.document_id == 1
        assert version.version_no == 1
        assert version.content_hash == "abc123"
        assert version.valid_from == date(2023, 1, 1)
        assert version.valid_to == date(2024, 8, 31)
        assert version.status == VersionStatus.VIGENTE

    def test_version_is_valid_at(self) -> None:
        """Test is_valid_at method."""
        version = DocumentVersion(
            document_id=1,
            version_no=1,
            content_hash="abc123",
            valid_from=date(2024, 9, 1),
            valid_to=date(2025, 8, 31),
            status=VersionStatus.VIGENTE,
        )

        # Date before valid_from
        assert not version.is_valid_at(date(2024, 8, 31))

        # Date on valid_from
        assert version.is_valid_at(date(2024, 9, 1))

        # Date in middle
        assert version.is_valid_at(date(2025, 3, 1))

        # Date on valid_to (exclusive)
        assert not version.is_valid_at(date(2025, 8, 31))

        # Date after valid_to
        assert not version.is_valid_at(date(2025, 9, 1))

    def test_version_is_valid_at_open_ended(self) -> None:
        """Test is_valid_at for version without valid_to."""
        version = DocumentVersion(
            document_id=1,
            version_no=1,
            content_hash="abc123",
            valid_from=date(2024, 9, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        # Date before valid_from
        assert not version.is_valid_at(date(2024, 8, 31))

        # Date on valid_from
        assert version.is_valid_at(date(2024, 9, 1))

        # Date far in future
        assert version.is_valid_at(date(2030, 1, 1))

    def test_version_repr(self) -> None:
        """Test DocumentVersion string representation."""
        version = DocumentVersion(
            id=1,
            document_id=1,
            version_no=2,
            content_hash="abc123",
            valid_from=date(2024, 9, 1),
            valid_to=date(2025, 8, 31),
            status=VersionStatus.VIGENTE,
        )

        expected = (
            "<DocumentVersion(id=1, doc=1, v=2, valid_from=2024-09-01, "
            "valid_to=2025-08-31, status=VersionStatus.VIGENTE)>"
        )
        assert repr(version) == expected

    def test_version_status_enum(self) -> None:
        """Test VersionStatus enum values."""
        assert VersionStatus.AGENDADA.value == "agendada"
        assert VersionStatus.VIGENTE.value == "vigente"
        assert VersionStatus.SUBSTITUIDA.value == "substituida"
        assert VersionStatus.REVOGADA.value == "revogada"


class TestChunk:
    """Tests for Chunk model."""

    def test_chunk_creation(self) -> None:
        """Test creating a Chunk."""
        chunk = Chunk(
            version_id=1,
            section="Section 1",
            position=0,
            page=1,
            text="Test content",
        )

        assert chunk.version_id == 1
        assert chunk.section == "Section 1"
        assert chunk.position == 0
        assert chunk.page == 1
        assert chunk.text == "Test content"

    def test_chunk_creation_minimal(self) -> None:
        """Test creating a Chunk with minimal fields."""
        chunk = Chunk(
            version_id=1,
            position=0,
            text="Test content",
        )

        assert chunk.version_id == 1
        assert chunk.section is None
        assert chunk.position == 0
        assert chunk.page is None
        assert chunk.text == "Test content"

    def test_chunk_repr(self) -> None:
        """Test Chunk string representation."""
        chunk = Chunk(
            id=1,
            version_id=1,
            section="Section 1",
            position=0,
            text="Test content",
        )

        assert repr(chunk) == "<Chunk(id=1, version=1, section='Section 1')>"


class TestContradiction:
    """Tests for Contradiction model."""

    def test_contradiction_creation(self) -> None:
        """Test creating a Contradiction."""
        contradiction = Contradiction(
            chunk_a_id=1,
            chunk_b_id=2,
            nli_score=0.85,
            nli_label="contradiction",
            status=ContradictionStatus.PENDENTE,
        )

        assert contradiction.chunk_a_id == 1
        assert contradiction.chunk_b_id == 2
        assert contradiction.nli_score == 0.85
        assert contradiction.nli_label == "contradiction"
        assert contradiction.status == ContradictionStatus.PENDENTE

    def test_contradiction_repr(self) -> None:
        """Test Contradiction string representation."""
        contradiction = Contradiction(
            id=1,
            chunk_a_id=1,
            chunk_b_id=2,
            nli_score=0.85,
            status=ContradictionStatus.PENDENTE,
        )

        expected = (
            "<Contradiction(id=1, a=1, b=2, score=0.85, status=ContradictionStatus.PENDENTE)>"
        )
        assert repr(contradiction) == expected

    def test_contradiction_status_enum(self) -> None:
        """Test ContradictionStatus enum values."""
        assert ContradictionStatus.CANDIDATA.value == "candidata"
        assert ContradictionStatus.PENDENTE.value == "pendente"
        assert ContradictionStatus.CONFIRMADA.value == "confirmada"
        assert ContradictionStatus.REJEITADA.value == "rejeitada"
        assert ContradictionStatus.DESCARTADA.value == "descartada"
        assert ContradictionStatus.RESOLVIDA.value == "resolvida"


class TestVersionStatusEnum:
    """Tests for VersionStatus enum."""

    def test_version_status_values(self) -> None:
        """Test VersionStatus enum has correct values."""
        statuses = [
            VersionStatus.AGENDADA,
            VersionStatus.VIGENTE,
            VersionStatus.SUBSTITUIDA,
            VersionStatus.REVOGADA,
        ]

        assert len(statuses) == 4

    def test_version_status_string_comparison(self) -> None:
        """Test VersionStatus can be compared with strings."""
        assert VersionStatus.VIGENTE == "vigente"
        assert VersionStatus.AGENDADA == "agendada"
        assert VersionStatus.SUBSTITUIDA == "substituida"
        assert VersionStatus.REVOGADA == "revogada"


class TestContradictionStatusEnum:
    """Tests for ContradictionStatus enum."""

    def test_contradiction_status_values(self) -> None:
        """Test ContradictionStatus enum has correct values."""
        statuses = [
            ContradictionStatus.CANDIDATA,
            ContradictionStatus.PENDENTE,
            ContradictionStatus.CONFIRMADA,
            ContradictionStatus.REJEITADA,
            ContradictionStatus.DESCARTADA,
            ContradictionStatus.RESOLVIDA,
        ]

        assert len(statuses) == 6

    def test_contradiction_status_string_comparison(self) -> None:
        """Test ContradictionStatus can be compared with strings."""
        assert ContradictionStatus.PENDENTE == "pendente"
        assert ContradictionStatus.CONFIRMADA == "confirmada"
        assert ContradictionStatus.REJEITADA == "rejeitada"

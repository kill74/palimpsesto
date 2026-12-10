"""Tests for temporal analyzer."""

from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest

from palimpsesto.db.models import Chunk, DocumentVersion, VersionStatus
from palimpsesto.temporal.analyzer import (
    Change,
    DiffResult,
    TemporalAnalyzer,
    TemporalError,
)


class TestTemporalAnalyzer:
    """Tests for TemporalAnalyzer class."""

    def test_analyzer_creation(self) -> None:
        """Test creating a TemporalAnalyzer."""
        mock_session = AsyncMock()
        analyzer = TemporalAnalyzer(session=mock_session)

        assert analyzer.session == mock_session

    @pytest.mark.asyncio
    async def test_diff_versions_not_found(self) -> None:
        """Test diff when versions not found."""
        mock_session = AsyncMock()

        # Mock result for version A (not found)
        mock_result_a = MagicMock()
        mock_result_a.scalar_one_or_none.return_value = None

        # Mock result for version B (found)
        version_b = DocumentVersion(
            id=2,
            document_id=1,
            version_no=2,
            content_hash="hash2",
            valid_from=date(2024, 9, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )
        mock_result_b = MagicMock()
        mock_result_b.scalar_one_or_none.return_value = version_b

        # Configure mock session to return different results
        mock_session.execute.side_effect = [mock_result_a, mock_result_b]

        analyzer = TemporalAnalyzer(session=mock_session)

        with pytest.raises(TemporalError):
            await analyzer.diff_versions(version_id_a=1, version_id_b=2)

    @pytest.mark.asyncio
    async def test_diff_versions_success(self) -> None:
        """Test successful diff between versions."""
        mock_session = AsyncMock()

        # Create mock versions
        version_a = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash1",
            valid_from=date(2023, 1, 1),
            valid_to=date(2024, 8, 31),
            status=VersionStatus.SUBSTITUIDA,
        )

        version_b = DocumentVersion(
            id=2,
            document_id=1,
            version_no=2,
            content_hash="hash2",
            valid_from=date(2024, 9, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        # Create mock chunks
        chunks_a = [
            Chunk(
                id=1,
                version_id=1,
                section="Section 1",
                position=0,
                text="22 dias úteis",
            ),
        ]

        chunks_b = [
            Chunk(
                id=2,
                version_id=2,
                section="Section 1",
                position=0,
                text="25 dias úteis",
            ),
        ]

        # Configure mock session
        mock_result_versions = MagicMock()
        mock_result_versions.scalar_one_or_none.side_effect = [version_a, version_b]

        mock_result_chunks_a = MagicMock()
        mock_result_chunks_a.scalars.return_value.all.return_value = chunks_a

        mock_result_chunks_b = MagicMock()
        mock_result_chunks_b.scalars.return_value.all.return_value = chunks_b

        mock_session.execute.side_effect = [
            mock_result_versions,  # Get version A
            mock_result_versions,  # Get version B
            mock_result_chunks_a,  # Get chunks A
            mock_result_chunks_b,  # Get chunks B
        ]

        analyzer = TemporalAnalyzer(session=mock_session)
        result = await analyzer.diff_versions(version_id_a=1, version_id_b=2)

        assert isinstance(result, DiffResult)
        assert result.version_a.id == 1
        assert result.version_b.id == 2
        assert len(result.changes) > 0
        assert "v1 to v2" in result.summary

    @pytest.mark.asyncio
    async def test_find_supersedes_candidates(self) -> None:
        """Test finding supersedes candidates."""
        mock_session = AsyncMock()

        # Create mock versions
        version_1 = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash1",
            valid_from=date(2023, 1, 1),
            valid_to=date(2024, 8, 31),
            status=VersionStatus.SUBSTITUIDA,
        )

        version_2 = DocumentVersion(
            id=2,
            document_id=1,
            version_no=2,
            content_hash="hash2",
            valid_from=date(2024, 9, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        # Create mock chunks
        chunks_1 = [
            Chunk(
                id=1,
                version_id=1,
                section="Section 1",
                position=0,
                text="22 dias úteis",
            ),
        ]

        chunks_2 = [
            Chunk(
                id=2,
                version_id=2,
                section="Section 1",
                position=0,
                text="25 dias úteis",
            ),
        ]

        # Configure mock session
        mock_result_versions = MagicMock()
        mock_result_versions.scalars.return_value.all.return_value = [version_1, version_2]

        mock_result_chunks_1 = MagicMock()
        mock_result_chunks_1.scalars.return_value.all.return_value = chunks_1

        mock_result_chunks_2 = MagicMock()
        mock_result_chunks_2.scalars.return_value.all.return_value = chunks_2

        # Chunk texts are preloaded once for all versions (texts-only query).
        mock_result_texts = MagicMock()
        mock_result_texts.all.return_value = [
            (1, chunks_1[0].text),
            (2, chunks_2[0].text),
        ]

        mock_session.execute.side_effect = [
            mock_result_versions,  # Get all versions
            mock_result_texts,  # Preload chunk texts (one query)
        ]

        analyzer = TemporalAnalyzer(session=mock_session)
        candidates = await analyzer.find_supersedes_candidates(
            document_id=1,
            min_similarity=0.3,
        )

        assert len(candidates) > 0
        assert candidates[0]["supersedes_id"] == 1
        assert candidates[0]["superseded_by_id"] == 2

    def test_meaning_changed_similar(self) -> None:
        """Test that similar texts are not flagged as meaning changed."""
        analyzer = TemporalAnalyzer(session=AsyncMock())

        text_a = "The vacation policy is 22 days per year."
        text_b = "The vacation policy is 22 days annually."

        # These are similar, so meaning should not change
        result = analyzer._meaning_changed(text_a, text_b)
        assert result is False

    def test_meaning_changed_different(self) -> None:
        """Test that different texts are flagged as meaning changed."""
        analyzer = TemporalAnalyzer(session=AsyncMock())

        text_a = "The vacation policy is 22 days per year."
        text_b = "Employees receive 30 days of paid leave annually plus sick leave."

        # These are different, so meaning should change
        result = analyzer._meaning_changed(text_a, text_b)
        assert result is True

    def test_calculate_similarity_identical(self) -> None:
        """Test similarity calculation for identical texts."""
        analyzer = TemporalAnalyzer(session=AsyncMock())

        chunks_a = [
            Chunk(id=1, version_id=1, position=0, text="Same text content"),
        ]
        chunks_b = [
            Chunk(id=2, version_id=2, position=0, text="Same text content"),
        ]

        similarity = analyzer._calculate_similarity(chunks_a, chunks_b)
        assert similarity == 1.0

    def test_calculate_similarity_different(self) -> None:
        """Test similarity calculation for different texts."""
        analyzer = TemporalAnalyzer(session=AsyncMock())

        chunks_a = [
            Chunk(id=1, version_id=1, position=0, text="Completely different content"),
        ]
        chunks_b = [
            Chunk(id=2, version_id=2, position=0, text="Totally unrelated text here"),
        ]

        similarity = analyzer._calculate_similarity(chunks_a, chunks_b)
        assert similarity < 0.5

    def test_calculate_similarity_empty(self) -> None:
        """Test similarity calculation for empty chunks."""
        analyzer = TemporalAnalyzer(session=AsyncMock())

        chunks_a = []
        chunks_b = [
            Chunk(id=2, version_id=2, position=0, text="Some text"),
        ]

        similarity = analyzer._calculate_similarity(chunks_a, chunks_b)
        assert similarity == 0.0

    def test_generate_summary_no_changes(self) -> None:
        """Test summary generation when no changes."""
        analyzer = TemporalAnalyzer(session=AsyncMock())

        version_a = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash1",
            valid_from=date(2023, 1, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        version_b = DocumentVersion(
            id=2,
            document_id=1,
            version_no=2,
            content_hash="hash2",
            valid_from=date(2024, 9, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        summary = analyzer._generate_summary([], version_a, version_b)
        assert "No changes" in summary

    def test_generate_summary_with_changes(self) -> None:
        """Test summary generation with changes."""
        analyzer = TemporalAnalyzer(session=AsyncMock())

        version_a = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash1",
            valid_from=date(2023, 1, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        version_b = DocumentVersion(
            id=2,
            document_id=1,
            version_no=2,
            content_hash="hash2",
            valid_from=date(2024, 9, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        changes = [
            Change(
                change_type="modified_meaning",
                section_a="Section 1",
                section_b="Section 1",
                text_a="22 days",
                text_b="25 days",
                description="Section 1 changed",
            ),
        ]

        summary = analyzer._generate_summary(changes, version_a, version_b)
        assert "v1 to v2" in summary
        assert "changed in meaning" in summary

    @pytest.mark.asyncio
    async def test_get_version_success(self) -> None:
        """Test getting a version successfully."""
        mock_session = AsyncMock()

        version = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash1",
            valid_from=date(2023, 1, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = version
        mock_session.execute.return_value = mock_result

        analyzer = TemporalAnalyzer(session=mock_session)
        result = await analyzer._get_version(1)

        assert result.id == 1

    @pytest.mark.asyncio
    async def test_get_version_not_found(self) -> None:
        """Test getting a version that doesn't exist."""
        mock_session = AsyncMock()

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_session.execute.return_value = mock_result

        analyzer = TemporalAnalyzer(session=mock_session)

        with pytest.raises(TemporalError):
            await analyzer._get_version(999)

    @pytest.mark.asyncio
    async def test_get_chunks(self) -> None:
        """Test getting chunks for a version."""
        mock_session = AsyncMock()

        chunks = [
            Chunk(id=1, version_id=1, position=0, text="Content 1"),
            Chunk(id=2, version_id=1, position=1, text="Content 2"),
        ]

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = chunks
        mock_session.execute.return_value = mock_result

        analyzer = TemporalAnalyzer(session=mock_session)
        result = await analyzer._get_chunks(1)

        assert len(result) == 2
        assert result[0].id == 1
        assert result[1].id == 2

    @pytest.mark.asyncio
    async def test_get_document_versions(self) -> None:
        """Test getting all versions of a document."""
        mock_session = AsyncMock()

        versions = [
            DocumentVersion(
                id=1,
                document_id=1,
                version_no=1,
                content_hash="hash1",
                valid_from=date(2023, 1, 1),
                valid_to=None,
                status=VersionStatus.VIGENTE,
            ),
            DocumentVersion(
                id=2,
                document_id=1,
                version_no=2,
                content_hash="hash2",
                valid_from=date(2024, 9, 1),
                valid_to=None,
                status=VersionStatus.VIGENTE,
            ),
        ]

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = versions
        mock_session.execute.return_value = mock_result

        analyzer = TemporalAnalyzer(session=mock_session)
        result = await analyzer._get_document_versions(1)

        assert len(result) == 2
        assert result[0].version_no == 1
        assert result[1].version_no == 2


class TestCompareSections:
    """Tests for section-level comparison (added/removed/modified/reformulated)."""

    def test_added_and_removed_sections(self) -> None:
        analyzer = TemporalAnalyzer(session=AsyncMock())
        changes = analyzer._compare_sections(
            [Chunk(text="um dois", section="Metodo", position=0)],
            [Chunk(text="tres quatro", section="Resultados", position=0)],
        )
        assert {c.change_type for c in changes} == {"added", "removed"}
        added = next(c for c in changes if c.change_type == "added")
        assert added.section_b == "Resultados"
        assert added.text_b == "tres quatro"
        removed = next(c for c in changes if c.change_type == "removed")
        assert removed.section_a == "Metodo"
        assert removed.text_a == "um dois"

    def test_unsectioned_chunks_use_position_key(self) -> None:
        analyzer = TemporalAnalyzer(session=AsyncMock())
        changes = analyzer._compare_sections(
            [Chunk(text="antigo", section=None, position=3)],
            [Chunk(text="novo", section=None, position=3)],
        )
        assert [c.change_type for c in changes] == ["modified_meaning"]
        assert changes[0].section_a == changes[0].section_b == "section_3"

    def test_identical_section_yields_no_change(self) -> None:
        analyzer = TemporalAnalyzer(session=AsyncMock())
        chunks = [Chunk(text="igual", section="S")]
        assert analyzer._compare_sections(chunks, chunks) == []

    def test_reformulated_vs_modified_meaning(self) -> None:
        analyzer = TemporalAnalyzer(session=AsyncMock())
        # Same words, reordered -> high Jaccard -> reformulated.
        reformulated = analyzer._compare_sections(
            [Chunk(text="prazo de trinta dias", section="S")],
            [Chunk(text="prazo trinta dias de", section="S")],
        )
        assert [c.change_type for c in reformulated] == ["reformulated"]
        # Mostly new words -> low Jaccard -> meaning changed.
        modified = analyzer._compare_sections(
            [Chunk(text="prazo de trinta dias", section="S")],
            [Chunk(text="multa pecuniaria elevada", section="S")],
        )
        assert [c.change_type for c in modified] == ["modified_meaning"]

    def test_meaning_changed_empty_side(self) -> None:
        analyzer = TemporalAnalyzer(session=AsyncMock())
        assert analyzer._meaning_changed("", "texto") is True
        assert analyzer._meaning_changed("texto", "") is True


class TestChange:
    """Tests for Change dataclass."""

    def test_change_creation(self) -> None:
        """Test creating a Change."""
        change = Change(
            change_type="added",
            section_a=None,
            section_b="New Section",
            text_a=None,
            text_b="New content",
            description="Section added",
        )

        assert change.change_type == "added"
        assert change.section_a is None
        assert change.section_b == "New Section"
        assert change.text_a is None
        assert change.text_b == "New content"
        assert change.description == "Section added"

    def test_change_creation_modified(self) -> None:
        """Test creating a modified Change."""
        change = Change(
            change_type="modified_meaning",
            section_a="Section 1",
            section_b="Section 1",
            text_a="22 days",
            text_b="25 days",
            description="Section 1 changed",
        )

        assert change.change_type == "modified_meaning"
        assert change.section_a == "Section 1"
        assert change.section_b == "Section 1"


class TestDiffResult:
    """Tests for DiffResult dataclass."""

    def test_diff_result_creation(self) -> None:
        """Test creating a DiffResult."""
        version_a = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash1",
            valid_from=date(2023, 1, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        version_b = DocumentVersion(
            id=2,
            document_id=1,
            version_no=2,
            content_hash="hash2",
            valid_from=date(2024, 9, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        changes = [
            Change(
                change_type="added",
                section_b="New Section",
                text_b="New content",
                description="Section added",
            ),
        ]

        diff_result = DiffResult(
            version_a=version_a,
            version_b=version_b,
            changes=changes,
            summary="Changes from v1 to v2",
        )

        assert diff_result.version_a.id == 1
        assert diff_result.version_b.id == 2
        assert len(diff_result.changes) == 1
        assert diff_result.summary == "Changes from v1 to v2"


class TestTemporalError:
    """Tests for TemporalError exception."""

    def test_temporal_error_creation(self) -> None:
        """Test creating a TemporalError."""
        error = TemporalError("Test error")

        assert str(error) == "Test error"
        assert isinstance(error, Exception)


class TestAnalyzerEdges:
    """Branches not exercised by the happy-path tests."""

    async def test_find_supersedes_descending_and_already_superseded(self) -> None:
        mock_session = AsyncMock()
        v1 = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="h1",
            valid_from=date(2023, 1, 1),
            status=VersionStatus.SUBSTITUIDA,
        )
        v2 = DocumentVersion(
            id=2,
            document_id=1,
            version_no=2,
            content_hash="h2",
            valid_from=date(2024, 1, 1),
            status=VersionStatus.VIGENTE,
            supersedes_id=1,
        )
        result = MagicMock()
        result.scalars.return_value.all.return_value = [v2, v1]  # descending valid_from
        mock_session.execute.return_value = result

        candidates = await TemporalAnalyzer(session=mock_session).find_supersedes_candidates(
            document_id=1
        )

        assert candidates == []  # already superseded -> skipped

    async def test_find_supersedes_error_is_temporal_error(self) -> None:
        mock_session = AsyncMock()
        mock_session.execute.side_effect = RuntimeError("db gone")
        with pytest.raises(TemporalError, match="Supersedes detection failed"):
            await TemporalAnalyzer(session=mock_session).find_supersedes_candidates(document_id=1)

    async def test_diff_sections_rejects_nli_without_predict(self) -> None:
        analyzer = TemporalAnalyzer(session=AsyncMock(), nli=object())
        chunks = [Chunk(id=1, version_id=1, section="S", position=0, text="texto")]
        with pytest.raises(TemporalError, match="nli must be NLIClassifier"):
            await analyzer._diff_sections(chunks, chunks)

    async def test_diff_sections_added_section_skips_summary(self) -> None:
        from palimpsesto.llm.nli import FakeNLI

        analyzer = TemporalAnalyzer(session=AsyncMock(), nli=FakeNLI())
        chunks_a = [Chunk(id=1, version_id=1, section="A", position=0, text="texto base")]
        chunks_b = [
            Chunk(id=1, version_id=1, section="A", position=0, text="texto base"),
            Chunk(id=2, version_id=1, section="B", position=1, text="secção nova"),
        ]
        changes = await analyzer._diff_sections(chunks_a, chunks_b)
        added = [c for c in changes if c.change_type == "adicionada"]
        assert added and added[0].summary is None

    def test_compare_sections_duplicate_keys(self) -> None:
        analyzer = TemporalAnalyzer(session=AsyncMock())
        chunks_a = [
            Chunk(id=1, version_id=1, section="S", position=0, text="igual"),
            Chunk(id=2, version_id=1, section="S", position=1, text="igual"),
        ]
        chunks_b = [
            Chunk(id=1, version_id=1, section="S", position=0, text="igual"),
            Chunk(id=2, version_id=1, section="S", position=1, text="igual"),
        ]
        assert analyzer._compare_sections(chunks_a, chunks_b) == []

    def test_calculate_similarity_no_words(self) -> None:
        analyzer = TemporalAnalyzer(session=AsyncMock())
        empty = [Chunk(id=1, version_id=1, section="S", position=0, text="")]
        other = [Chunk(id=2, version_id=1, section="S", position=0, text="palavras")]
        assert analyzer._calculate_similarity(empty, other) == 0.0

    def test_generate_summary_counts_each_change_type(self) -> None:
        from palimpsesto.temporal.analyzer import Change

        analyzer = TemporalAnalyzer(session=AsyncMock())
        version_a = DocumentVersion(
            id=1, document_id=1, version_no=1, content_hash="a", valid_from=date(2023, 1, 1)
        )
        version_b = DocumentVersion(
            id=2, document_id=1, version_no=2, content_hash="b", valid_from=date(2024, 1, 1)
        )
        no_modified = analyzer._generate_summary(
            [
                Change("adicionada"),
                Change("removida"),
                Change("reformulada_mesmo_significado"),
            ],
            version_a,
            version_b,
        )
        with_modified = analyzer._generate_summary(
            [Change("alterada_no_significado")], version_a, version_b
        )
        assert "added" in no_modified and "reformulated" in no_modified
        assert "changed in meaning" in with_modified

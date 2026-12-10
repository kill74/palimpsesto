"""Tests for ingestion pipeline."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from palimpsesto.db.models import Document, DocumentVersion, VersionStatus
from palimpsesto.ingest.pipeline import IngestionError, IngestionPipeline


class _SavepointCM:
    """No-op async context manager standing in for a SAVEPOINT."""

    async def __aenter__(self) -> None:
        """Enter the savepoint scope."""
        return

    async def __aexit__(self, *_exc: object) -> None:
        """Exit without suppressing exceptions."""
        return


class TestIngestionPipeline:
    """Tests for IngestionPipeline class."""

    @pytest.fixture
    def mock_session(self) -> AsyncMock:
        """Create a mock database session."""
        session = AsyncMock()
        session.add = MagicMock()
        session.flush = AsyncMock()
        session.refresh = AsyncMock()
        session.begin_nested = MagicMock(return_value=_SavepointCM())
        return session

    @pytest.fixture
    def pipeline(self, mock_session: AsyncMock) -> IngestionPipeline:
        """Create an IngestionPipeline with mock session."""
        return IngestionPipeline(session=mock_session)

    @pytest.fixture
    def test_file(self, tmp_path: Path) -> Path:
        """Create a test file."""
        test_file = tmp_path / "test.md"
        test_file.write_text("# Test Document\n\nThis is test content.")
        return test_file

    @pytest.mark.asyncio
    async def test_ingest_document_success(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
        test_file: Path,
    ) -> None:
        """Test successful document ingestion."""
        # Mock document creation
        mock_document = Document(
            id=1,
            title="Test Document",
        )

        # Mock version creation
        DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="test_hash",
            valid_from=date(2024, 1, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        # Mock the _get_or_create_document method
        with (
            patch.object(
                IngestionPipeline,
                "_get_or_create_document",
                return_value=mock_document,
            ) as mock_get_doc,
            patch.object(
                IngestionPipeline,
                "_get_next_version_no",
                return_value=1,
            ) as mock_get_version,
            patch.object(
                IngestionPipeline,
                "_find_version_by_hash",
                return_value=None,
            ) as mock_find_hash,
            patch.object(
                IngestionPipeline,
                "_update_version_status",
                return_value=None,
            ) as mock_update_status,
            patch("palimpsesto.ingest.pipeline.parse_document") as mock_parse,
        ):
            mock_parse.return_value = MagicMock(
                text="Test content",
                sections=[],
            )

            with (
                patch(
                    "palimpsesto.ingest.pipeline.compute_file_hash",
                    return_value="test_hash",
                ),
                patch(
                    "palimpsesto.ingest.pipeline.chunk_document",
                    return_value=[],
                ),
                patch("palimpsesto.ingest.pipeline.Snapshot") as mock_snapshot,
            ):
                mock_snapshot.return_value.create_snapshot.return_value = (
                    "test_hash",
                    "/path/to/snapshot",
                )

                result = await pipeline.ingest_document(
                    file_path=test_file,
                    title="Test Document",
                    valid_from=date(2024, 1, 1),
                )

                assert result is not None
                mock_get_doc.assert_called_once()
                mock_get_version.assert_called_once()
                mock_find_hash.assert_called_once()
                mock_update_status.assert_called_once()

    @pytest.mark.asyncio
    async def test_ingest_document_existing_version(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
        test_file: Path,
    ) -> None:
        """Test ingesting a document that already exists."""
        # Mock document
        mock_document = Document(
            id=1,
            title="Test Document",
        )

        # Mock existing version
        existing_version = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="test_hash",
            valid_from=date(2024, 1, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        with (
            patch.object(
                IngestionPipeline,
                "_get_or_create_document",
                return_value=mock_document,
            ),
            patch.object(
                IngestionPipeline,
                "_get_next_version_no",
                return_value=1,
            ),
            patch.object(
                IngestionPipeline,
                "_find_version_by_hash",
                return_value=existing_version,
            ) as mock_find_hash,
            patch("palimpsesto.ingest.pipeline.parse_document") as mock_parse,
        ):
            mock_parse.return_value = MagicMock(
                text="Test content",
                sections=[],
            )

            with patch(
                "palimpsesto.ingest.pipeline.compute_file_hash",
                return_value="test_hash",
            ):
                result = await pipeline.ingest_document(
                    file_path=test_file,
                    title="Test Document",
                    valid_from=date(2024, 1, 1),
                )

                # Should return existing version
                assert result.id == existing_version.id
                mock_find_hash.assert_called_once()

    @pytest.mark.asyncio
    async def test_ingest_document_nonexistent_file(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test ingesting a nonexistent file raises error."""
        nonexistent_file = Path("/nonexistent/file.md")

        with pytest.raises(IngestionError):
            await pipeline.ingest_document(
                file_path=nonexistent_file,
                title="Test Document",
                valid_from=date(2024, 1, 1),
            )

    @pytest.mark.asyncio
    async def test_ingest_folder_success(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
        tmp_path: Path,
    ) -> None:
        """Test successful folder ingestion."""
        # Create test files
        (tmp_path / "file1.md").write_text("# File 1\nContent")
        (tmp_path / "file2.md").write_text("# File 2\nContent")

        # Mock the ingest_document method
        mock_version = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash",
            valid_from=date(2024, 1, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        with patch.object(
            IngestionPipeline,
            "ingest_document",
            return_value=mock_version,
        ) as mock_ingest:
            result = await pipeline.ingest_folder(
                folder_path=tmp_path,
                title="Test Document",
                valid_from=date(2024, 1, 1),
            )

            assert len(result) == 2
            assert mock_ingest.call_count == 2

    @pytest.mark.asyncio
    async def test_ingest_folder_nonexistent(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test ingesting a nonexistent folder raises error."""
        nonexistent_folder = Path("/nonexistent/folder")

        with pytest.raises(IngestionError):
            await pipeline.ingest_folder(
                folder_path=nonexistent_folder,
                title="Test Document",
                valid_from=date(2024, 1, 1),
            )

    @pytest.mark.asyncio
    async def test_get_or_create_document_existing(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test getting existing document."""
        mock_document = Document(
            id=1,
            title="Test Document",
        )

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_document
        mock_session.execute.return_value = mock_result

        result = await pipeline._get_or_create_document(
            title="Test Document",
            source_uri="https://example.com",
        )

        assert result.id == 1
        assert result.title == "Test Document"

    @pytest.mark.asyncio
    async def test_get_or_create_document_new(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test creating new document."""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_session.execute.return_value = mock_result
        nested = MagicMock()
        nested.__aenter__ = AsyncMock(return_value=None)
        nested.__aexit__ = AsyncMock(return_value=False)
        mock_session.begin_nested = MagicMock(return_value=nested)  # sync call -> async CM

        result = await pipeline._get_or_create_document(
            title="New Document",
            source_uri="https://example.com",
        )

        assert result.title == "New Document"
        mock_session.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_or_create_document_race_uses_winner(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """A concurrent insert loses the unique constraint: re-select the winner."""
        from sqlalchemy.exc import IntegrityError

        first = MagicMock()
        first.scalar_one_or_none.return_value = None
        winner = MagicMock()
        winner.title = "New Document"
        winner_result = MagicMock()
        winner_result.scalar_one_or_none.return_value = winner
        mock_session.execute.side_effect = [first, winner_result]
        nested = MagicMock()
        nested.__aenter__ = AsyncMock(return_value=None)
        nested.__aexit__ = AsyncMock(return_value=False)
        mock_session.begin_nested = MagicMock(return_value=nested)  # sync call -> async CM
        mock_session.flush.side_effect = IntegrityError("dup", None, Exception("unique"))

        result = await pipeline._get_or_create_document(title="New Document", source_uri=None)
        assert result is winner

    @pytest.mark.asyncio
    async def test_get_next_version_no_existing(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test getting next version number for existing document."""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = 2  # Existing versions: 1, 2
        mock_session.execute.return_value = mock_result

        result = await pipeline._get_next_version_no(document_id=1)

        assert result == 3  # Next version is 3

    @pytest.mark.asyncio
    async def test_get_next_version_no_new_document(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test getting next version number for new document."""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None  # No existing versions
        mock_session.execute.return_value = mock_result

        result = await pipeline._get_next_version_no(document_id=1)

        assert result == 1  # First version

    @pytest.mark.asyncio
    async def test_find_version_by_hash_found(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test finding version by hash - found."""
        existing_version = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="test_hash",
            valid_from=date(2024, 1, 1),
            valid_to=None,
            status=VersionStatus.VIGENTE,
        )

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = existing_version
        mock_session.execute.return_value = mock_result

        result = await pipeline._find_version_by_hash(
            document_id=1,
            content_hash="test_hash",
        )

        assert result is not None
        assert result.id == 1

    @pytest.mark.asyncio
    async def test_find_version_by_hash_not_found(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test finding version by hash - not found."""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_session.execute.return_value = mock_result

        result = await pipeline._find_version_by_hash(
            document_id=1,
            content_hash="nonexistent_hash",
        )

        assert result is None

    @pytest.mark.asyncio
    async def test_update_version_status_future(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test updating version status for future version."""
        version = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash",
            valid_from=date(2030, 1, 1),  # Future date
            valid_to=None,
            status=VersionStatus.AGENDADA,
        )

        await pipeline._update_version_status(version)

        assert version.status == VersionStatus.AGENDADA

    @pytest.mark.asyncio
    async def test_update_version_status_past(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test updating version status for past version."""
        version = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash",
            valid_from=date(2023, 1, 1),
            valid_to=date(2024, 8, 31),  # Past date
            status=VersionStatus.VIGENTE,
        )

        await pipeline._update_version_status(version)

        assert version.status == VersionStatus.SUBSTITUIDA

    @pytest.mark.asyncio
    async def test_update_version_status_current(
        self,
        pipeline: IngestionPipeline,
        mock_session: AsyncMock,
    ) -> None:
        """Test updating version status for current version."""
        version = DocumentVersion(
            id=1,
            document_id=1,
            version_no=1,
            content_hash="hash",
            valid_from=date(2024, 1, 1),
            valid_to=None,  # Open-ended
            status=VersionStatus.VIGENTE,
        )

        await pipeline._update_version_status(version)

        assert version.status == VersionStatus.VIGENTE


class TestIngestionError:
    """Tests for IngestionError exception."""

    def test_ingestion_error_creation(self) -> None:
        """Test creating an IngestionError."""
        error = IngestionError("Test error")

        assert str(error) == "Test error"
        assert isinstance(error, Exception)

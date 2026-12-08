"""Tests for snapshot management."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimpsesto.ingest.snapshot import Snapshot, SnapshotError


class TestSnapshot:
    """Tests for Snapshot class."""

    @pytest.fixture
    def snapshot(self, tmp_path: Path) -> Snapshot:
        """Create a Snapshot instance for testing."""
        return Snapshot(data_dir=tmp_path / "data")

    @pytest.fixture
    def test_file(self, tmp_path: Path) -> Path:
        """Create a test file."""
        test_file = tmp_path / "test.md"
        test_file.write_text("# Test Document\n\nThis is test content.")
        return test_file

    def test_snapshot_creation(self, tmp_path: Path) -> None:
        """Test creating a Snapshot."""
        data_dir = tmp_path / "data"
        snapshot = Snapshot(data_dir=data_dir)

        assert snapshot.data_dir == data_dir
        assert snapshot.snapshots_dir == data_dir / "snapshots"

    def test_create_snapshot(self, snapshot: Snapshot, test_file: Path) -> None:
        """Test creating a snapshot."""
        content_hash, snapshot_path = snapshot.create_snapshot(
            test_file, document_id=1, version_no=1
        )

        assert len(content_hash) == 64  # SHA-256 hex digest
        assert Path(snapshot_path).exists()
        assert Path(snapshot_path).is_file()

    def test_create_snapshot_nonexistent_file(self, snapshot: Snapshot, tmp_path: Path) -> None:
        """Test creating a snapshot of a nonexistent file raises error."""
        nonexistent_file = tmp_path / "nonexistent.md"

        with pytest.raises(SnapshotError):
            snapshot.create_snapshot(nonexistent_file, document_id=1, version_no=1)

    def test_get_snapshot_path(self, snapshot: Snapshot, test_file: Path) -> None:
        """Test getting snapshot path."""
        _, snapshot_path = snapshot.create_snapshot(test_file, document_id=1, version_no=1)

        retrieved_path = snapshot.get_snapshot_path(document_id=1, version_no=1)

        assert retrieved_path is not None
        assert str(retrieved_path) == snapshot_path

    def test_get_snapshot_path_nonexistent(self, snapshot: Snapshot) -> None:
        """Test getting snapshot path for nonexistent snapshot."""
        result = snapshot.get_snapshot_path(document_id=999, version_no=999)
        assert result is None

    def test_delete_snapshot(self, snapshot: Snapshot, test_file: Path) -> None:
        """Test deleting a snapshot."""
        _, snapshot_path = snapshot.create_snapshot(test_file, document_id=1, version_no=1)

        result = snapshot.delete_snapshot(document_id=1, version_no=1)

        assert result is True
        assert not Path(snapshot_path).exists()

    def test_delete_snapshot_nonexistent(self, snapshot: Snapshot) -> None:
        """Test deleting a nonexistent snapshot."""
        result = snapshot.delete_snapshot(document_id=999, version_no=999)
        assert result is False

    def test_list_snapshots(self, snapshot: Snapshot, test_file: Path) -> None:
        """Test listing snapshots."""
        # Create two snapshots
        hash1, _ = snapshot.create_snapshot(test_file, document_id=1, version_no=1)
        hash2, _ = snapshot.create_snapshot(test_file, document_id=1, version_no=2)

        snapshots = snapshot.list_snapshots(document_id=1)

        assert len(snapshots) == 2
        assert snapshots[0][0] == 1  # version_no
        assert snapshots[1][0] == 2  # version_no

    def test_list_snapshots_empty(self, snapshot: Snapshot) -> None:
        """Test listing snapshots for document with no snapshots."""
        snapshots = snapshot.list_snapshots(document_id=999)
        assert snapshots == []

    def test_create_multiple_snapshots(self, snapshot: Snapshot, test_file: Path) -> None:
        """Test creating multiple snapshots."""
        hash1, path1 = snapshot.create_snapshot(test_file, document_id=1, version_no=1)
        hash2, path2 = snapshot.create_snapshot(test_file, document_id=1, version_no=2)

        assert hash1 == hash2  # Same file, same hash
        assert path1 != path2  # Different paths
        assert Path(path1).exists()
        assert Path(path2).exists()

    def test_create_snapshots_different_documents(
        self, snapshot: Snapshot, test_file: Path
    ) -> None:
        """Test creating snapshots for different documents."""
        hash1, path1 = snapshot.create_snapshot(test_file, document_id=1, version_no=1)
        hash2, path2 = snapshot.create_snapshot(test_file, document_id=2, version_no=1)

        assert Path(path1).exists()
        assert Path(path2).exists()
        # Different document IDs, so different directories
        assert "1" in str(path1)
        assert "2" in str(path2)

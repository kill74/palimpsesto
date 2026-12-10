"""Tests for snapshot management."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from palimpsesto.config import settings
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

    def test_tenant_snapshot_roundtrip(self, snapshot: Snapshot, test_file: Path) -> None:
        """Explicit-tenant create/get/list/delete round-trips in its segment."""
        content_hash, snapshot_path = snapshot.create_snapshot(
            test_file, document_id=1, version_no=1, tenant_id="tenant-a"
        )
        expected_path = (
            snapshot.snapshots_dir / "tenant-a" / "1" / "v1" / f"{content_hash[:12]}-test.md"
        )

        assert Path(snapshot_path) == expected_path
        assert expected_path.exists()
        # The pipeline's discard path derivation agrees with the writer.
        assert (
            snapshot.snapshot_path_for("tenant-a", 1, 1, f"{content_hash[:12]}-test.md")
            == expected_path
        )
        assert (
            snapshot.get_snapshot_path(document_id=1, version_no=1, tenant_id="tenant-a")
            == expected_path
        )
        assert snapshot.list_snapshots(document_id=1, tenant_id="tenant-a") == [(1, content_hash)]

        # Tenantless (default-tenant) lookups cannot see or delete it.
        default_segment = Snapshot._tenant_segment(settings.default_tenant)
        assert default_segment != "tenant-a"
        assert snapshot.get_snapshot_path(document_id=1, version_no=1) is None
        assert snapshot.list_snapshots(document_id=1) == []
        assert snapshot.delete_snapshot(document_id=1, version_no=1) is False
        assert expected_path.exists()

        assert snapshot.delete_snapshot(document_id=1, version_no=1, tenant_id="tenant-a") is True
        assert not expected_path.exists()

    def test_traversal_tenant_id_sanitized_to_hash_segment(
        self, snapshot: Snapshot, test_file: Path
    ) -> None:
        """Crafted tenant ids map to a t-<hash> segment inside snapshots."""
        evil = "../evil tenant"
        expected_segment = "t-" + hashlib.sha256(evil.encode()).hexdigest()[:16]

        assert Snapshot._tenant_segment(evil) == expected_segment
        assert Snapshot._tenant_segment("..") == ("t-" + hashlib.sha256(b"..").hexdigest()[:16])
        assert Snapshot._tenant_segment("tenant-a_1.2") == "tenant-a_1.2"

        content_hash, snapshot_path = snapshot.create_snapshot(
            test_file, document_id=1, version_no=1, tenant_id=evil
        )

        assert Path(snapshot_path).parent.parent.parent.name == expected_segment
        assert Path(snapshot_path).resolve().is_relative_to(snapshot.snapshots_dir.resolve())
        assert snapshot.get_snapshot_path(document_id=1, version_no=1, tenant_id=evil) == Path(
            snapshot_path
        )
        assert snapshot.list_snapshots(document_id=1, tenant_id=evil) == [(1, content_hash)]

    def test_default_tenant_compat_for_tenantless_calls(
        self, snapshot: Snapshot, test_file: Path
    ) -> None:
        """Old-style calls without tenant_id land in the default segment."""
        content_hash, snapshot_path = snapshot.create_snapshot(
            test_file, document_id=1, version_no=1
        )
        filename = f"{content_hash[:12]}-test.md"
        segment = Snapshot._tenant_segment(settings.default_tenant)

        assert Path(snapshot_path) == (snapshot.snapshots_dir / segment / "1" / "v1" / filename)
        assert Path(snapshot_path).exists()
        assert snapshot.get_snapshot_path(document_id=1, version_no=1) == Path(snapshot_path)
        assert snapshot.list_snapshots(document_id=1) == [(1, content_hash)]
        assert snapshot.snapshot_path_for(None, 1, 1, filename) == Path(snapshot_path)
        assert snapshot.snapshot_path_for(settings.default_tenant, 1, 1, filename) == Path(
            snapshot_path
        )

        assert snapshot.delete_snapshot(document_id=1, version_no=1) is True
        assert not Path(snapshot_path).exists()

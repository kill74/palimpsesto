"""File snapshot management for document versioning."""

from __future__ import annotations

import shutil
from pathlib import Path

from palimpsesto.config import settings
from palimpsesto.ingest.hash import compute_file_hash


class SnapshotError(Exception):
    """Error during snapshot creation."""


class Snapshot:
    """Manages file snapshots for document versioning."""

    def __init__(self, data_dir: Path | None = None) -> None:
        """Store data directory for snapshots; defaults to `settings.data_dir`."""
        self.data_dir = data_dir or settings.data_dir
        self.snapshots_dir = self.data_dir / "snapshots"
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    def create_snapshot(
        self,
        source_path: Path,
        document_id: int,
        version_no: int,
    ) -> tuple[str, str]:
        """Create a snapshot of a file.

        Args:
            source_path: Path to the source file.
            document_id: ID of the document this version belongs to.
            version_no: Version number.

        Returns:
            Tuple of (content_hash, snapshot_path).

        Raises:
            SnapshotError: If source file doesn't exist.
        """
        if not source_path.exists():
            raise SnapshotError(f"Source file not found: {source_path}")

        # Compute content hash
        content_hash = compute_file_hash(source_path)

        # Create snapshot directory structure
        doc_dir = self.snapshots_dir / str(document_id)
        doc_dir.mkdir(parents=True, exist_ok=True)

        # Create version-specific snapshot
        version_dir = doc_dir / f"v{version_no}"
        version_dir.mkdir(parents=True, exist_ok=True)

        # Copy file to snapshot location
        snapshot_path = version_dir / source_path.name
        shutil.copy2(source_path, snapshot_path)

        # Write hash to metadata file
        meta_path = version_dir / "meta.txt"
        meta_path.write_text(f"hash: {content_hash}\nsource: {source_path}\n")

        return content_hash, str(snapshot_path)

    def get_snapshot_path(
        self,
        document_id: int,
        version_no: int,
    ) -> Path | None:
        """Get the path to a snapshot if it exists.

        Args:
            document_id: Document ID.
            version_no: Version number.

        Returns:
            Path to the snapshot file, or None if not found.
        """
        doc_dir = self.snapshots_dir / str(document_id)
        version_dir = doc_dir / f"v{version_no}"

        if not version_dir.exists():
            return None

        # Find the first file in the directory (excluding meta.txt)
        for item in version_dir.iterdir():
            if item.name != "meta.txt" and item.is_file():
                return item

        return None

    def delete_snapshot(
        self,
        document_id: int,
        version_no: int,
    ) -> bool:
        """Delete a snapshot.

        Args:
            document_id: Document ID.
            version_no: Version number.

        Returns:
            True if deleted, False if not found.
        """
        version_dir = self.snapshots_dir / str(document_id) / f"v{version_no}"

        if not version_dir.exists():
            return False

        shutil.rmtree(version_dir)
        return True

    def list_snapshots(
        self,
        document_id: int,
    ) -> list[tuple[int, str]]:
        """List all snapshots for a document.

        Args:
            document_id: Document ID.

        Returns:
            List of (version_no, content_hash) tuples.
        """
        doc_dir = self.snapshots_dir / str(document_id)
        if not doc_dir.exists():
            return []

        snapshots = []
        for version_dir in doc_dir.iterdir():
            if version_dir.is_dir() and version_dir.name.startswith("v"):
                version_no = int(version_dir.name[1:])
                meta_path = version_dir / "meta.txt"
                if meta_path.exists():
                    content = meta_path.read_text()
                    for line in content.splitlines():
                        if line.startswith("hash: "):
                            content_hash = line[6:].strip()
                            snapshots.append((version_no, content_hash))
                            break

        return sorted(snapshots, key=lambda x: x[0])

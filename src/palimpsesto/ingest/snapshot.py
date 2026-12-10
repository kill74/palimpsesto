"""On-disk raw-file snapshots, one per ingested document version.

Layout: ``<data_dir>/snapshots/<document_id>/v<version_no>/`` containing a
copy of the source file named ``<content_hash[:12]>-<source name>`` plus a
``meta.txt`` sidecar recording the full hash and source path.

Key invariants and why they exist:

* The content-hash filename prefix makes the path unique per distinct
  content, so concurrent ingests racing for the same version slot never
  clobber each other's snapshot file. Re-ingesting identical content under
  the same slot intentionally overwrites the same path (idempotent).
* ``meta.txt`` is shared per version directory, so it always describes the
  most recent ``create_snapshot`` call for that slot -- with racing distinct
  contents it can diverge from an orphaned snapshot file (see the pipeline's
  conflict handling, which deliberately leaks rather than deletes).
* Lookup helpers do not hash-verify what they find: ``get_snapshot_path``
  returns the first non-meta file in the version directory.

Failure modes: only a missing source raises ``SnapshotError``. Copy and
metadata-write failures (disk full, permissions) propagate as ``OSError``
unwrapped, and construction creates the snapshots directory eagerly.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from palimpsesto.config import settings
from palimpsesto.ingest.hash import compute_file_hash


class SnapshotError(Exception):
    """Snapshot creation failed for a checked precondition (missing source)."""


class Snapshot:
    """Store raw source files under ``<data_dir>/snapshots`` per version.

    Constructing an instance creates the snapshots directory (``mkdir``
    with parents), so instantiation has a filesystem side effect and any
    ``OSError`` from that creation propagates to the caller.
    """

    def __init__(self, data_dir: Path | None = None) -> None:
        """Bind the snapshots root, creating it if necessary.

        Args:
            data_dir: Base data directory; snapshots live under its
                ``snapshots`` subdirectory. Defaults to ``settings.data_dir``.
                The directory is created eagerly (with parents) so later
                snapshot creation never has to race directory setup.
        """
        self.data_dir = data_dir or settings.data_dir
        self.snapshots_dir = self.data_dir / "snapshots"
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    def create_snapshot(
        self,
        source_path: Path,
        document_id: int,
        version_no: int,
        content_hash: str | None = None,
    ) -> tuple[str, str]:
        """Copy a source file into its version snapshot path.

        Args:
            source_path: Path to the source file to copy. Must exist.
            document_id: ID of the document this version belongs to; used
                as a path component, so it must be the persisted ID.
            version_no: Version number; used as the ``v<version_no>``
                path component.
            content_hash: Precomputed SHA-256 of the source file. Callers
                that already hashed the file (the pipeline) pass it in to
                avoid a second full read; computed here when omitted or
                empty. Its first 12 characters prefix the snapshot filename.

        Returns:
            Tuple of ``(content_hash, snapshot_path)`` where the path is a
            string inside ``snapshots/<document_id>/v<version_no>/``.

        Raises:
            SnapshotError: If ``source_path`` does not exist.

        Notes:
            ``OSError`` from directory creation, the ``shutil.copy2`` copy,
            or the ``meta.txt`` write (e.g. disk full, permissions)
            propagates unwrapped; on such a failure a partial snapshot file
            may remain, and cleaning it up is the caller's job (the pipeline
            discards only its own attempt's file).
            Blocking filesystem IO throughout; async callers offload via
            ``asyncio.to_thread``. ``copy2`` preserves source metadata
            (timestamps), which the pipeline's stat-guarded discard relies
            on indirectly via the copy's own signature. The ``meta.txt``
            sidecar is (re)written for the whole version directory on every
            call, regardless of which content file was just copied.
        """
        if not source_path.exists():
            raise SnapshotError(f"Source file not found: {source_path}")

        # Compute content hash (callers that already hashed the file pass it
        # in, avoiding a second full read).
        content_hash = content_hash or compute_file_hash(source_path)

        # Create snapshot directory structure
        doc_dir = self.snapshots_dir / str(document_id)
        doc_dir.mkdir(parents=True, exist_ok=True)

        # Create version-specific snapshot
        version_dir = doc_dir / f"v{version_no}"
        version_dir.mkdir(parents=True, exist_ok=True)

        # Copy file to snapshot location. The content-hash prefix makes the
        # name unique per distinct content, so concurrent ingests of the
        # same version slot never clobber each other's snapshot file.
        snapshot_path = version_dir / f"{content_hash[:12]}-{source_path.name}"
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
        """Return the first snapshot file found for a version slot.

        Args:
            document_id: Document ID (path component).
            version_no: Version number (``v<version_no>`` path component).

        Returns:
            Path to the first non-``meta.txt`` file in the version
            directory, or ``None`` when the directory does not exist or
            holds no file. Directory iteration order is not sorted, so when
            a slot holds several hash-prefixed files (e.g. an orphan from a
            lost race) which one is returned is unspecified, and the file is
            not verified against ``meta.txt``'s recorded hash.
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
        """Delete a whole version directory, including every snapshot file.

        Args:
            document_id: Document ID (path component).
            version_no: Version number (``v<version_no>`` path component).

        Returns:
            ``True`` when the version directory existed and was removed
            recursively, ``False`` when it did not exist. This removes
            *all* hash-prefixed files and ``meta.txt`` in the slot -- unlike
            the pipeline's per-attempt discard, it is not scoped to one
            ingest attempt and must never be used for race cleanup.
            ``OSError`` from the recursive removal propagates unwrapped.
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
        """List ``(version_no, content_hash)`` pairs recorded for a document.

        Args:
            document_id: Document ID (path component).

        Returns:
            Pairs sorted by version number, read from each ``v<version_no>``
            directory's ``meta.txt``. Version directories without a
            ``meta.txt`` or without a ``hash:`` line are silently skipped,
            as are ``v``-prefixed directories with a non-numeric suffix, so
            the result reflects recorded metadata, not files on disk.
        """
        doc_dir = self.snapshots_dir / str(document_id)
        if not doc_dir.exists():
            return []

        snapshots = []
        for version_dir in doc_dir.iterdir():
            if version_dir.is_dir() and version_dir.name.startswith("v"):
                try:
                    version_no = int(version_dir.name[1:])
                except ValueError:
                    continue  # stray v-prefixed dir (e.g. "vendor"): not a version slot
                meta_path = version_dir / "meta.txt"
                if meta_path.exists():
                    content = meta_path.read_text()
                    for line in content.splitlines():
                        if line.startswith("hash: "):
                            content_hash = line[6:].strip()
                            snapshots.append((version_no, content_hash))
                            break

        return sorted(snapshots, key=lambda x: x[0])

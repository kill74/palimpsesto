"""On-disk raw-file snapshots, one per ingested document version.

Layout:
``<data_dir>/snapshots/<tenant_segment>/<document_id>/v<version_no>/``
containing a copy of the source file named
``<content_hash[:12]>-<source name>`` plus a ``meta.txt`` sidecar
recording the full hash and source path. The tenant segment keeps one
tenant's snapshots (and lookups) from colliding with or escaping into
another's tree; see :meth:`Snapshot._tenant_segment`.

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

Failure modes: a missing source or an invalid path component raises
``SnapshotError``. Copy and metadata-write failures (disk full,
permissions) propagate as ``OSError`` unwrapped. Construction is
side-effect free: the snapshots directory is created lazily by
:meth:`create_snapshot`.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from palimpsesto.config import settings
from palimpsesto.ingest.hash import compute_file_hash


class SnapshotError(Exception):
    """Snapshot creation failed for a checked precondition (missing source)."""


class Snapshot:
    """Store raw source files under ``<data_dir>/snapshots`` per version.

    Every version slot lives under a tenant segment first
    (``snapshots/<tenant_segment>/<document_id>/v<version_no>/``), so
    tenants never share a directory tree.

    Constructing an instance has no filesystem side effect (pipeline
    construction happens inside async handlers, where an eager ``mkdir``
    would block the event loop); the snapshots directory is created
    lazily by :meth:`create_snapshot`, which already runs off-loop.
    """

    def __init__(self, data_dir: Path | None = None) -> None:
        """Bind the snapshots root without touching the filesystem.

        Args:
            data_dir: Base data directory; snapshots live under its
                ``snapshots`` subdirectory. Defaults to ``settings.data_dir``.
        """
        self.data_dir = data_dir or settings.data_dir
        self.snapshots_dir = self.data_dir / "snapshots"

    @staticmethod
    def _tenant_segment(tenant_id: str | None) -> str:
        """Return a filesystem-safe path segment for ``tenant_id``.

        Safe ids (``^[A-Za-z0-9_.-]+$``, excluding ``"."`` and ``".."``)
        are used unchanged. Anything else -- path separators, ``.`` /
        ``..``, empty, whitespace, unicode, non-strings (e.g. a mock
        document's attribute in tests) -- is replaced by
        ``"t-"`` plus the first 16 hex chars of its SHA-256, so a
        crafted tenant id can never traverse out of the snapshots tree
        while still mapping deterministically to one segment.

        Args:
            tenant_id: Tenant identifier to map to a directory name.

        Returns:
            ``tenant_id`` unchanged when filesystem-safe, otherwise
            ``t-<sha256[:16]>``.
        """
        if (
            isinstance(tenant_id, str)
            and tenant_id
            and len(tenant_id) <= 64
            and re.fullmatch(r"[A-Za-z0-9_.-]+", tenant_id)
            and tenant_id not in {".", ".."}
        ):
            return tenant_id
        raw = tenant_id if isinstance(tenant_id, str) else str(tenant_id or "")
        return "t-" + hashlib.sha256(raw.encode()).hexdigest()[:16]

    @staticmethod
    def _validate_component_ids(document_id: int, version_no: int) -> None:
        """Reject non-integer/negative ids that would corrupt the layout.

        Path components are built with ``str(document_id)``; a crafted
        value (``"../evil"``, an absolute path) must never be able to
        escape the version directory, so both ids are required to be
        genuine non-negative ints.

        Args:
            document_id: Document ID path component.
            version_no: Version number path component.

        Raises:
            SnapshotError: If either id is not a non-negative int.
        """
        for label, value in (("document_id", document_id), ("version_no", version_no)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise SnapshotError(f"invalid {label} for snapshot path: {value!r}")

    @staticmethod
    def _safe_filename(filename: str) -> str:
        """Validate and bound one snapshot filename component.

        The filename must be a bare basename (no separators, no ``..``,
        not absolute) so it cannot escape the version directory, and it
        is truncated to 255 UTF-8 bytes preserving the extension — the
        ``<hash12>-`` prefix otherwise pushes a legal 254-char source
        filename past the filesystem limit at snapshot time.

        Args:
            filename: Candidate snapshot filename.

        Returns:
            The validated (possibly truncated) bare filename.

        Raises:
            SnapshotError: If ``filename`` is not a bare basename.
        """
        if (
            not filename
            or filename in {".", ".."}
            or "\x00" in filename
            or "/" in filename
            or "\\" in filename
            or Path(filename).name != filename
        ):
            raise SnapshotError(f"invalid snapshot filename: {filename!r}")
        if len(filename.encode("utf-8")) <= 255:
            return filename
        suffix = Path(filename).suffix
        budget = 255 - len(suffix.encode("utf-8"))
        if budget < 1:
            trimmed = filename
            while trimmed and len(trimmed.encode("utf-8")) > 255:
                trimmed = trimmed[:-1]
            return trimmed
        stem = filename[: -len(suffix)] if suffix else filename
        while stem and len(stem.encode("utf-8")) > budget:
            stem = stem[:-1]
        return stem + suffix

    def snapshot_path_for(
        self,
        tenant_id: str | None,
        document_id: int,
        version_no: int,
        filename: str,
    ) -> Path:
        """Return the expected snapshot path for one file in a version slot.

        This is the single source of truth for the on-disk layout: both
        :meth:`create_snapshot` (which writes the file there) and the
        pipeline's pre-copy discard bookkeeping (which must know the
        path before the copy starts) derive it here, so writer and
        cleaner can never disagree about where a snapshot lives.

        Args:
            tenant_id: Owning tenant; ``None``/empty falls back to
                ``settings.default_tenant`` (backwards compatibility for
                pre-tenant callers), then through
                :meth:`_tenant_segment`.
            document_id: Document ID (path component).
            version_no: Version number (``v<version_no>`` component).
            filename: Snapshot filename, e.g.
                ``<content_hash[:12]>-<source name>``.

        Returns:
            ``snapshots/<tenant_segment>/<document_id>/v<version_no>/<filename>``
            under this store's data directory (not created -- pure
            path computation).

        Raises:
            SnapshotError: If a path component fails validation or the
                resolved path would escape the snapshots tree.
        """
        self._validate_component_ids(document_id, version_no)
        segment = self._tenant_segment(tenant_id or settings.default_tenant)
        path = (
            self.snapshots_dir
            / segment
            / str(document_id)
            / f"v{version_no}"
            / self._safe_filename(filename)
        )
        # Defense in depth: the resolved path must stay inside the
        # snapshots tree even if a component ever slips past validation.
        if not path.resolve().is_relative_to(self.snapshots_dir.resolve()):
            raise SnapshotError(f"snapshot path escapes snapshots tree: {filename!r}")
        return path

    def create_snapshot(
        self,
        source_path: Path,
        document_id: int,
        version_no: int,
        content_hash: str | None = None,
        tenant_id: str | None = None,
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
            tenant_id: Owning tenant; selects the tenant segment atop the
                snapshot path. ``None``/empty falls back to
                ``settings.default_tenant`` for backwards compatibility.

        Returns:
            Tuple of ``(content_hash, snapshot_path)`` where the path is a
            string inside
            ``snapshots/<tenant_segment>/<document_id>/v<version_no>/``.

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

        # Copy file to snapshot location. The content-hash prefix makes the
        # name unique per distinct content, so concurrent ingests of the
        # same version slot never clobber each other's snapshot file. The
        # path comes from snapshot_path_for so the pipeline's expected
        # discard path (computed before the copy) always agrees.
        snapshot_path = self.snapshot_path_for(
            tenant_id,
            document_id,
            version_no,
            f"{content_hash[:12]}-{source_path.name}",
        )
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, snapshot_path)

        # Write hash to metadata file
        meta_path = snapshot_path.parent / "meta.txt"
        meta_path.write_text(f"hash: {content_hash}\nsource: {source_path}\n")

        return content_hash, str(snapshot_path)

    def get_snapshot_path(
        self,
        document_id: int,
        version_no: int,
        tenant_id: str | None = None,
    ) -> Path | None:
        """Return the first snapshot file found for a version slot.

        Args:
            document_id: Document ID (path component).
            version_no: Version number (``v<version_no>`` path component).
            tenant_id: Owning tenant (selects the tenant segment);
                ``None``/empty falls back to ``settings.default_tenant``.

        Returns:
            Path to the first non-``meta.txt`` file in the version
            directory, or ``None`` when the directory does not exist or
            holds no file. Directory iteration order is not sorted, so when
            a slot holds several hash-prefixed files (e.g. an orphan from a
            lost race) which one is returned is unspecified, and the file is
            not verified against ``meta.txt``'s recorded hash.

        Raises:
            SnapshotError: If an id fails validation or the resolved
                path would escape the snapshots tree.
        """
        self._validate_component_ids(document_id, version_no)
        segment = self._tenant_segment(tenant_id or settings.default_tenant)
        doc_dir = self.snapshots_dir / segment / str(document_id)
        version_dir = doc_dir / f"v{version_no}"
        if not version_dir.resolve().is_relative_to(self.snapshots_dir.resolve()):
            raise SnapshotError("snapshot path escapes snapshots tree")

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
        tenant_id: str | None = None,
    ) -> bool:
        """Delete a whole version directory, including every snapshot file.

        Args:
            document_id: Document ID (path component).
            version_no: Version number (``v<version_no>`` path component).
            tenant_id: Owning tenant (selects the tenant segment);
                ``None``/empty falls back to ``settings.default_tenant``,
                so a tenantless delete can never remove another
                tenant's slot.

        Raises:
            SnapshotError: If an id fails validation or the resolved
                delete path would escape the snapshots tree.

        Returns:
            ``True`` when the version directory existed and was removed
            recursively, ``False`` when it did not exist. This removes
            *all* hash-prefixed files and ``meta.txt`` in the slot -- unlike
            the pipeline's per-attempt discard, it is not scoped to one
            ingest attempt and must never be used for race cleanup.
            ``OSError`` from the recursive removal propagates unwrapped.
        """
        self._validate_component_ids(document_id, version_no)
        segment = self._tenant_segment(tenant_id or settings.default_tenant)
        version_dir = self.snapshots_dir / segment / str(document_id) / f"v{version_no}"
        if not version_dir.resolve().is_relative_to(self.snapshots_dir.resolve()):
            raise SnapshotError("snapshot delete path escapes snapshots tree")

        if not version_dir.exists():
            return False

        shutil.rmtree(version_dir)
        return True

    def list_snapshots(
        self,
        document_id: int,
        tenant_id: str | None = None,
    ) -> list[tuple[int, str]]:
        """List ``(version_no, content_hash)`` pairs recorded for a document.

        Args:
            document_id: Document ID (path component).
            tenant_id: Owning tenant (selects the tenant segment);
                ``None``/empty falls back to ``settings.default_tenant``.

        Returns:
            Pairs sorted by version number, read from each ``v<version_no>``
            directory's ``meta.txt``. Version directories without a
            ``meta.txt`` or without a ``hash:`` line are silently skipped,
            as are ``v``-prefixed directories with a non-numeric suffix, so
            the result reflects recorded metadata, not files on disk.

        Raises:
            SnapshotError: If the document id fails validation or the
                resolved path would escape the snapshots tree.
        """
        self._validate_component_ids(document_id, 0)
        segment = self._tenant_segment(tenant_id or settings.default_tenant)
        doc_dir = self.snapshots_dir / segment / str(document_id)
        if not doc_dir.resolve().is_relative_to(self.snapshots_dir.resolve()):
            raise SnapshotError("snapshot path escapes snapshots tree")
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

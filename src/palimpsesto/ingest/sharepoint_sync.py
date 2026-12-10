"""Drive one SharePoint delta sync into the normal ingestion pipeline.

Orchestration only: the connector (``SharePointDeltaSource``) supplies
delta items, version history and resumable state, ``fetch_content``
supplies version bytes, and the normal ``IngestionPipeline`` owns
versions, temporal fields, tenancy and chunking. Graph is never allowed
to write Palimpsesto rows directly -- every synced version goes through
the same ``ingest_document`` path as a local file, with the item path as
title, the version's modification date as ``valid_from``, and
``sharepoint://<item_id>`` as ``source_uri`` (no explicit version number:
the pipeline auto-assigns and deduplicates by content hash).

Resume/idempotency contract, precisely:

* The delta is fetched with ``commit=False``. Nothing -- neither the
  delta token nor item keys via ``source.commit`` -- is committed until
  *every* item on the aggregated page has been processed, so a partial
  failure propagates and the next run resumes from the previous token.
* Duplicate suppression happens at fetch time inside the source: items
  whose idempotency key already matches the stored key never reach this
  module. This loop itself performs no per-item key check.
* On failure mid-page, items completed earlier in the loop have already
  had their keys recorded via ``state.set_item_key`` (immediately visible
  for ``InMemorySyncState``; transactional for ``DbSyncState``), while the
  token still has not advanced. A retry therefore re-fetches from the old
  token and the source drops those completed items by key.
* Deleted items only forget their key. No pipeline call is made for a
  tombstone, so already-ingested local versions are left untouched.
* Downloaded bytes land in a temporary file (suffix from the item name)
  because the pipeline ingests from a path; the file is unlinked in a
  ``finally`` whether ingestion succeeds or raises. The bytes themselves
  are held in memory by ``fetch_content`` -- bounding that download is
  the fetcher's job (``GraphClient.get_bytes`` caps it by default).
"""

from __future__ import annotations

import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol

from palimpsesto.connectors.sharepoint import (
    DriveItem,
    SharePointDeltaSource,
    SharePointVersion,
    SyncState,
)


class IngestPipeline(Protocol):
    """Minimal ingestion surface the sync needs (satisfied by the real pipeline).

    Structural typing keeps the sync testable with a recording fake and
    decoupled from ``IngestionPipeline``'s concrete class. Return values
    are ignored by the sync -- only success/failure matters, because the
    resume contract keys off exceptions, not results.
    """

    async def ingest_document(
        self,
        file_path: Path,
        title: str,
        valid_from: date,
        valid_to: date | None = None,
        source_uri: str | None = None,
        version_no: int | None = None,
    ) -> object:
        """Ingest one document version from ``file_path``.

        Args:
            file_path: Local file holding the version's bytes (a temp file
                staged by the sync).
            title: Document title (the item's path or name).
            valid_from: Version validity start (modification date).
            valid_to: Optional validity end.
            source_uri: Optional origin URI recorded for the document.
            version_no: Optional explicit version number; the sync passes
                none, letting the pipeline assign and deduplicate.

        Returns:
            The created version object (ignored by the sync).
        """
        ...


# Downloads one item version's bytes. Kept as a callback (rather than
# calling Graph here) so the sync stays transport-agnostic and testable:
# production callers wire this to GraphClient.get_bytes on the version's
# content URL, inheriting its redirect policy and streaming size cap.
ContentFetcher = Callable[[DriveItem, SharePointVersion], Awaitable[bytes]]


@dataclass
class SyncReport:
    """Counts describing one ``sync_sharepoint`` run.

    ``items`` counts non-deleted items seen, ``deleted`` tombstones,
    ``versions`` the versions enumerated across non-deleted items, and
    ``ingested`` the versions actually ingested (always 0 in dry-run).
    A report is only returned on success -- on failure the exception
    propagates and no partial report survives.
    """

    tenant_id: str
    drive_id: str
    dry_run: bool
    items: int = 0
    deleted: int = 0
    versions: int = 0
    ingested: int = 0


async def sync_sharepoint(
    source: SharePointDeltaSource,
    state: SyncState,
    pipeline: IngestPipeline,
    fetch_content: ContentFetcher,
    *,
    dry_run: bool = False,
) -> SyncReport:
    """Sync one aggregated delta page: ingest every version of every changed item.

    Flow: fetch the delta uncommitted -> for tombstones, forget the item
    key -> for each live item, enumerate its versions, download each
    version's bytes to a temp file, ingest it, then record its
    idempotency key -> finally commit the page (token + keys) through the
    source. Folder items are not special-cased here: they flow through
    the same versions/download path as files. See the module docstring
    for the exact resume semantics on mid-page failure.

    Args:
        source: Bound SharePoint delta source (tenant/drive already set);
            its ``delta``/``versions``/``commit`` calls are the only Graph
            traffic besides ``fetch_content``.
        state: Sync-state store (delta token + idempotency keys), passed
            to the source and updated per item as items complete.
        pipeline: Normal ingestion pipeline (see ``IngestPipeline``).
        fetch_content: Downloads one item version's bytes. Called once
            per version, sequentially, and never in dry-run.
        dry_run: When ``True``, still fetch the delta and enumerate
            versions (network reads), but download nothing, ingest
            nothing, write/remove no keys, and commit no token -- the
            report then describes the work a real run would do.

    Returns:
        ``SyncReport`` counts for the processed page (``ingested`` stays
        0 in dry-run). Errors from Graph, ``fetch_content`` or ingestion
        propagate; in that case the delta token is not committed, the
        temp file for the failing version is still removed, and a retry
        resumes from the previous token.

    Raises:
        BaseException: Propagated unchanged (temp file removed first) on
            write failure or cancellation while staging a download.
            (Graph/fetch/ingestion failures likewise propagate after
            temp-file cleanup; the page token is not committed.)
    """
    page = await source.delta(state, commit=False)
    report = SyncReport(tenant_id=source.tenant_id, drive_id=source.drive_id, dry_run=dry_run)
    for item in page.items:
        if item.deleted:
            report.deleted += 1
            if not dry_run:
                await state.remove_item_key(source.tenant_id, source.drive_id, item.item_id)
            continue
        report.items += 1
        versions = await source.versions(item.item_id)
        for version in versions:
            report.versions += 1
            if dry_run:
                continue
            content = await fetch_content(item, version)
            suffix = Path(item.name).suffix or ".txt"
            # The write stays inside the try/finally: a disk-full OSError
            # here must not leak the delete=False temp file.
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
                temp_path = Path(handle.name)
                try:
                    handle.write(content)
                except BaseException:
                    temp_path.unlink(missing_ok=True)
                    raise
            try:
                await pipeline.ingest_document(
                    file_path=temp_path,
                    title=item.path or item.name,
                    valid_from=version.last_modified.date(),
                    source_uri=f"sharepoint://{item.item_id}",
                )
                report.ingested += 1
            finally:
                temp_path.unlink(missing_ok=True)
        if not dry_run:
            await state.set_item_key(
                source.tenant_id, source.drive_id, item.item_id, item.idempotency_key
            )
    if not dry_run:
        await source.commit(state, page)
    return report


__all__ = ["ContentFetcher", "IngestPipeline", "SyncReport", "sync_sharepoint"]

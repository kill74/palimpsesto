"""SharePoint/Graph delta sync into the normal ingestion path.

Orchestrates an existing connector (`SharePointDeltaSource`) and the normal
`IngestionPipeline`: Graph is only the source of bytes + metadata; versions,
temporal fields, tenancy and chunking stay in the pipeline.

Resumability: the delta token and item keys are committed **only after** a
page is fully processed, so a partial failure resumes from the previous token.
Items already ingested are skipped by their idempotency key.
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
    """Minimal pipeline surface needed by the sync."""

    async def ingest_document(
        self,
        file_path: Path,
        title: str,
        valid_from: date,
        valid_to: date | None = None,
        source_uri: str | None = None,
        version_no: int | None = None,
    ) -> object:
        """Ingest one document version."""
        ...


ContentFetcher = Callable[[DriveItem, SharePointVersion], Awaitable[bytes]]


@dataclass
class SyncReport:
    """Outcome of one delta page (no hidden writes in dry-run)."""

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
    """Process one delta page and ingest every version of every changed item.

    Args:
        source: Bound SharePoint delta source (tenant/drive already set).
        state: Sync-state store (delta token + idempotency keys).
        pipeline: Normal ingestion pipeline.
        fetch_content: Downloads the bytes of one item version.
        dry_run: Read the delta and list work, but write nothing.

    Returns:
        Counts for the processed page. Errors from Graph or ingestion propagate;
        the delta token is not committed, so the page is retried.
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
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
                handle.write(content)
                temp_path = Path(handle.name)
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

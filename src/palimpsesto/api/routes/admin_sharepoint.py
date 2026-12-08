"""Admin-only SharePoint/Graph sync trigger (idempotent, audited).

The sync itself is in `palimpsesto.ingest.sharepoint_sync`; this route only
binds credentials, tenant and the DB session. Requests are rate-limited by the
global middleware and require the `admin` role (see `api/rbac.py`).
"""

from __future__ import annotations

import os
from dataclasses import asdict
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.connectors.sharepoint import DriveItem, SharePointVersion
from palimpsesto.data_lifecycle import write_audit
from palimpsesto.db.session import get_db

router = APIRouter(prefix="/admin/sharepoint", tags=["admin-sharepoint"])


class SharePointSyncRequest(BaseModel):
    """One SharePoint drive to sync into a tenant."""

    tenant: str = Field(..., min_length=1, max_length=64)
    site_id: str = Field(..., min_length=1, max_length=200)
    drive_id: str = Field(..., min_length=1, max_length=200)
    dry_run: bool = True


@router.post("/sync")
async def trigger_sync(
    request: SharePointSyncRequest, db: AsyncSession = Depends(get_db)
) -> dict[str, object]:
    """Run one delta-sync page for a SharePoint drive and return real counts.

    Idempotent: the sync state and per-item keys make repeated calls safe.
    Without Graph credentials nothing runs, an audit entry is written and the
    response is 503 (never a fake success).
    """
    request_id = uuid4().hex
    scope = f"{request.site_id}/{request.drive_id}"
    token = os.environ.get("PALIMPSESTO_GRAPH_TOKEN")
    if not token:
        await write_audit(
            db,
            tenant=request.tenant,
            actor="api:admin",
            action="sharepoint_sync",
            scope=scope,
            counts={"started": 0},
            request_id=request_id,
        )
        await db.commit()
        raise HTTPException(
            status_code=503,
            detail="Graph credentials are not configured (PALIMPSESTO_GRAPH_TOKEN)",
        )
    from palimpsesto.connectors.graph import GraphClient
    from palimpsesto.connectors.sharepoint import DbSyncState, SharePointDeltaSource
    from palimpsesto.ingest.pipeline import IngestionPipeline
    from palimpsesto.ingest.sharepoint_sync import sync_sharepoint

    async with GraphClient(token) as client:
        source = SharePointDeltaSource(
            client, site_id=request.site_id, drive_id=request.drive_id, tenant_id=request.tenant
        )

        async def fetch(item: DriveItem, version: SharePointVersion) -> bytes:
            """Download one item version's content from Graph."""
            url = f"{source.base_url}/items/{item.item_id}/versions/{version.version_id}/content"
            return await client.get_bytes(url)

        report = await sync_sharepoint(
            source,
            DbSyncState(db),
            IngestionPipeline(db),
            fetch,
            dry_run=request.dry_run,
        )
    await write_audit(
        db,
        tenant=request.tenant,
        actor="api:admin",
        action="sharepoint_sync",
        scope=scope,
        counts={
            "items": report.items,
            "versions": report.versions,
            "ingested": report.ingested,
            "deleted": report.deleted,
        },
        request_id=request_id,
    )
    await db.commit()
    return asdict(report)


__all__ = ["SharePointSyncRequest", "router", "trigger_sync"]

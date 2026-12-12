"""Admin-only SharePoint delta-sync trigger (admin role, audited, idempotent).

The sync engine lives in ``palimpsesto.ingest.sharepoint_sync``; this
route only binds the pieces the engine cannot know about: the Graph
credential (``PALIMPSESTO_GRAPH_TOKEN`` env var), the tenant binding
(shared ``_enforce_tenant`` guard from ``admin_data`` -- a SharePoint
drive can never be synced into another tenant in OIDC mode), the
tenant-scoped DB session, and the audit row. Requests additionally
pass the global rate limiter and the RBAC admin check.

Failure honesty is the contract here: without Graph credentials
nothing runs, an audit entry with zero counts is committed, and the
response is 503 -- never a fake-success payload with zeroed counts.
Every completed run (including dry-runs) is audited with real counts.
"""

from __future__ import annotations

import logging
import os
from dataclasses import asdict
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.routes.admin_data import _enforce_tenant
from palimpsesto.connectors.sharepoint import DriveItem, SharePointVersion
from palimpsesto.data_lifecycle import write_audit
from palimpsesto.db.session import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/sharepoint", tags=["admin-sharepoint"])


class SharePointSyncRequest(BaseModel):
    """One SharePoint drive (``site_id``/``drive_id``) to sync into ``tenant``.

    ``dry_run`` defaults to True: the sync walks one delta page and
    reports what *would* change without ingesting. There is no
    confirmation token on this route -- a sync only adds/updates
    content -- unlike the destructive admin-data operations.
    """

    tenant: str = Field(..., min_length=1, max_length=64)
    site_id: str = Field(..., min_length=1, max_length=200)
    drive_id: str = Field(..., min_length=1, max_length=200)
    dry_run: bool = True


@router.post("/sync")
async def trigger_sync(
    request: SharePointSyncRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Run one delta-sync page for a SharePoint drive; return real counts.

    Args:
        request: Tenant, ``site_id``/``drive_id`` scope, and ``dry_run``.
        http_request: Current request, for the tenant guard/audit actor.
        db: Tenant-scoped session; sync state, ingested rows, and the
            audit entry all commit (or roll back) together with it.

    Returns:
        The sync report as a dict (``items``/``versions``/``ingested``/
        ``deleted``). Idempotent: persisted delta state and per-item
        idempotency keys make repeated calls safe rather than
        duplicative. ``dry_run`` reports the same shape without
        ingesting anything.

    Raises:
        HTTPException: 503 when ``PALIMPSESTO_GRAPH_TOKEN`` is unset --
            after committing an audit entry with ``started: 0``, so the
            misconfiguration is visible in the audit trail, never
            disguised as a successful empty sync. 403 ``tenant
            mismatch`` from the shared tenant guard otherwise.
    """
    actor = _enforce_tenant(http_request, request.tenant)
    request_id = uuid4().hex
    scope = f"{request.site_id}/{request.drive_id}"
    from palimpsesto.config import settings as _settings

    token = os.environ.get("PALIMPSESTO_GRAPH_TOKEN") or _settings.graph_token
    if not token:
        await write_audit(
            db,
            tenant=request.tenant,
            actor=actor,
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
    from palimpsesto.connectors.graph import GraphClient, GraphError
    from palimpsesto.connectors.sharepoint import DbSyncState, SharePointDeltaSource
    from palimpsesto.ingest.pipeline import IngestionError, IngestionPipeline
    from palimpsesto.ingest.sharepoint_sync import sync_sharepoint

    try:
        async with GraphClient(token) as client:
            source = SharePointDeltaSource(
                client,
                site_id=request.site_id,
                drive_id=request.drive_id,
                tenant_id=request.tenant,
            )

            async def fetch(item: DriveItem, version: SharePointVersion) -> bytes:
                """Download one item version's content bytes from Graph.

                Args:
                    item: Drive item being synced (its id is URL-quoted).
                    version: Version to download (its id is URL-quoted).

                Returns:
                    Raw content bytes for ingestion. Graph errors propagate
                    to the sync engine's handling.
                """
                from urllib.parse import quote

                url = (
                    f"{source.base_url}/items/{quote(item.item_id, safe='')}"
                    f"/versions/{quote(version.version_id, safe='')}/content"
                )
                return await client.get_bytes(url)

            report = await sync_sharepoint(
                source,
                DbSyncState(db),
                IngestionPipeline(db),
                fetch,
                dry_run=request.dry_run,
            )
    except (GraphError, IngestionError) as exc:
        # Failed attempts must leave an audit trace too (successes below
        # do). Roll back partial page writes first, then audit + commit in
        # a fresh transaction; the client sees a sanitized 503.
        logger.exception("SharePoint sync failed")
        try:
            await db.rollback()
            # The rollback ended the transaction and killed the
            # transaction-local RLS GUC: rebind before the audit INSERT
            # or it fails the policy check and the failure audit is lost.
            from palimpsesto.db.session import rebind_rls_tenant

            await rebind_rls_tenant(db)
            await write_audit(
                db,
                tenant=request.tenant,
                actor=actor,
                action="sharepoint_sync",
                scope=scope,
                counts={"started": 0, "error": 1},
                request_id=request_id,
            )
            await db.commit()
        except Exception:
            logger.exception("Failed to audit failed SharePoint sync attempt")
        raise HTTPException(status_code=503, detail="sharepoint sync failed") from exc
    await write_audit(
        db,
        tenant=request.tenant,
        actor=actor,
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

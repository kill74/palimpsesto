"""Admin-only data-lifecycle routes (export/erase/retention), audited.

Destructive operations default to dry-run and need an explicit confirmation
token. Technical controls only — not a GDPR/compliance claim.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto import data_lifecycle
from palimpsesto.db.session import get_db

router = APIRouter(prefix="/admin/data", tags=["admin-data"])


class ExportRequest(BaseModel):
    """Export one tenant's data."""

    tenant: str = Field(..., min_length=1, max_length=64)


class EraseRequest(BaseModel):
    """Erase a tenant or one document (dry-run by default)."""

    tenant: str = Field(..., min_length=1, max_length=64)
    document_id: int | None = None
    dry_run: bool = True
    confirm: str | None = None


class RetentionRequest(BaseModel):
    """Retire fully expired documents older than N days (dry-run by default)."""

    tenant: str = Field(..., min_length=1, max_length=64)
    older_than_days: int = Field(..., ge=0)
    dry_run: bool = True
    confirm: str | None = None


@router.post("/export")
async def export_data(
    request: ExportRequest, db: AsyncSession = Depends(get_db)
) -> StreamingResponse:
    """Stream a tenant's data as JSONL; the manifest travels in a header."""
    fd, name = tempfile.mkstemp(suffix=".jsonl")
    path = Path(name)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        manifest = await data_lifecycle.export_tenant(db, request.tenant, handle)

    def _iter() -> Iterator[bytes]:
        """Yield the temp file in bounded chunks, then delete it."""
        try:
            with path.open("rb") as file:
                yield from iter(lambda: file.read(65536), b"")
        finally:
            path.unlink(missing_ok=True)

    return StreamingResponse(
        _iter(),
        media_type="application/x-ndjson",
        headers={"X-Palimpsesto-Manifest": json.dumps(manifest, ensure_ascii=False)},
    )


@router.post("/erase")
async def erase_data(
    request: EraseRequest, db: AsyncSession = Depends(get_db)
) -> dict[str, object]:
    """Erase a tenant or a document; dry-run unless `dry_run=false` + token."""
    request_id = uuid4().hex
    if request.document_id is not None:
        return await data_lifecycle.erase_document(
            db,
            request.tenant,
            request.document_id,
            actor="api:admin",
            dry_run=request.dry_run,
            confirm=request.confirm,
            request_id=request_id,
        )
    return await data_lifecycle.erase_tenant(
        db,
        request.tenant,
        actor="api:admin",
        dry_run=request.dry_run,
        confirm=request.confirm,
        request_id=request_id,
    )


@router.post("/retention")
async def apply_retention_policy(
    request: RetentionRequest, db: AsyncSession = Depends(get_db)
) -> dict[str, object]:
    """Retire fully expired documents; dry-run unless confirmed."""
    return await data_lifecycle.apply_retention(
        db,
        request.tenant,
        request.older_than_days,
        actor="api:admin",
        dry_run=request.dry_run,
        confirm=request.confirm,
        request_id=uuid4().hex,
    )

"""Document timeline endpoint (``GET /documents/{id}/timeline``, reader).

Returns every version row of one document ordered by ``version_no``,
carrying both the valid-time and knowledge-time intervals verbatim,
so clients can render how the system's belief about a document
evolved. Unlike the version *list* endpoint, this route DOES
existence-check the document: an absent id is a 404, not an empty
page, because an empty timeline for a typo would be
indistinguishable from a real document with no versions.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Path as APIPath
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import I64_MAX, TimelineResponse, TimelineVersion
from palimpsesto.db.models import Document, DocumentVersion
from palimpsesto.db.session import get_db

router = APIRouter(prefix="/documents", tags=["timeline"])


@router.get("/{document_id}/timeline", response_model=TimelineResponse)
async def get_document_timeline(
    document_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    db: AsyncSession = Depends(get_db),
) -> TimelineResponse:
    """Return one document's versions as a timeline ordered by version number.

    Args:
        document_id: Document primary key.
        db: Tenant-scoped session.

    Returns:
        The document id/title plus every version row ordered by
        ``version_no`` ascending, each projected with both temporal
        intervals (``valid_*`` and ``known_*``), its current
        ``status``, ``supersedes_id`` link, and ``content_hash``.

    Raises:
        HTTPException: 404 ``Document not found`` when no document
            with that id exists in the caller's tenant.
    """
    result = await db.execute(select(Document).where(Document.id == document_id))
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    versions_result = await db.execute(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version_no)
    )
    versions = versions_result.scalars().all()

    return TimelineResponse(
        document_id=document.id,
        title=document.title,
        versions=[
            TimelineVersion(
                version_id=version.id,
                version_no=version.version_no,
                status=version.status.value,
                valid_from=version.valid_from,
                valid_to=version.valid_to,
                known_from=version.known_from,
                known_to=version.known_to,
                supersedes_id=version.supersedes_id,
                content_hash=version.content_hash,
            )
            for version in versions
        ],
    )

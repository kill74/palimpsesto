"""Diff routes."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import ChangeResponse, DiffRequest, DiffResponse, VersionResponse
from palimpsesto.db.session import get_db
from palimpsesto.temporal.analyzer import TemporalAnalyzer, TemporalError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/diff", tags=["diff"])


@router.get("", response_model=DiffResponse)
async def diff(
    doc: int = Query(..., description="Document ID"),
    from_version: int = Query(..., description="From version number"),
    to_version: int = Query(..., description="To version number"),
    db: AsyncSession = Depends(get_db),
) -> DiffResponse:
    """Compare two document versions."""
    try:
        # Get version IDs from version numbers
        from sqlalchemy import select

        from palimpsesto.db.models import DocumentVersion

        # Find version by number
        result = await db.execute(
            select(DocumentVersion).where(
                DocumentVersion.document_id == doc,
                DocumentVersion.version_no == from_version,
            )
        )
        version_a = result.scalar_one_or_none()

        result = await db.execute(
            select(DocumentVersion).where(
                DocumentVersion.document_id == doc,
                DocumentVersion.version_no == to_version,
            )
        )
        version_b = result.scalar_one_or_none()

        if not version_a or not version_b:
            raise HTTPException(
                status_code=404,
                detail="Version not found",
            )

        # Perform diff
        analyzer = TemporalAnalyzer(db)
        diff_result = await analyzer.diff_versions(
            version_id_a=version_a.id,
            version_id_b=version_b.id,
        )

        # Convert to response schema
        changes = [
            ChangeResponse(
                change_type=c.change_type,
                section_a=c.section_a,
                section_b=c.section_b,
                text_a=c.text_a,
                text_b=c.text_b,
                description=c.description,
                similarity=c.similarity,
                nli_ab=c.nli_ab,
                nli_ba=c.nli_ba,
                summary=c.summary,
                excerpt_before=c.excerpt_before,
                excerpt_after=c.excerpt_after,
                nli_score=c.nli_score,
                nli_score_ab=c.nli_score_ab,
                nli_score_ba=c.nli_score_ba,
                nli_available=c.nli_available,
                nli_status=c.nli_status,
                alignment_mode=c.alignment_mode,
                alignment_method=c.alignment_method,
                alignment_confidence=c.alignment_confidence,
                change_kind=c.change_kind,
                text_source=c.text_source,
                low_confidence=c.low_confidence,
                is_metadata=c.is_metadata,
            )
            for c in diff_result.changes
        ]

        return DiffResponse(
            version_a=VersionResponse.model_validate(version_a),
            version_b=VersionResponse.model_validate(version_b),
            changes=changes,
            summary=diff_result.summary,
            alignment_mode=changes[0].alignment_mode if changes else "semantic",
        )

    except HTTPException:
        raise  # 404 etc. must not be converted to a generic 500
    except TemporalError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as exc:
        logger.exception("Diff failed")
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.post("", response_model=DiffResponse)
async def diff_post(
    request: DiffRequest,
    db: AsyncSession = Depends(get_db),
) -> DiffResponse:
    """Compare two document versions (POST version)."""
    return await diff(
        doc=request.document_id,
        from_version=request.from_version,
        to_version=request.to_version,
        db=db,
    )

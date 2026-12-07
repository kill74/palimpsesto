"""Supersedes routes."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import SupersedesCandidate, SupersedesResponse
from palimpsesto.db.models import Document
from palimpsesto.db.session import get_db
from palimpsesto.temporal.analyzer import TemporalAnalyzer, TemporalError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/supersedes", tags=["supersedes"])


@router.get("/suggestions", response_model=SupersedesResponse)
async def get_supersedes_suggestions(
    document_id: int | None = Query(None, description="Document ID to analyze"),
    min_similarity: float = Query(0.5, ge=0.0, le=1.0, description="Minimum similarity"),
    db: AsyncSession = Depends(get_db),
) -> SupersedesResponse:
    """Get supersedes suggestions for documents."""
    analyzer = TemporalAnalyzer(db)

    try:
        if document_id:
            # Check if document exists
            result = await db.execute(select(Document).where(Document.id == document_id))
            document = result.scalar_one_or_none()
            if not document:
                raise HTTPException(status_code=404, detail="Document not found")

            # Get suggestions for specific document
            candidates = await analyzer.find_supersedes_candidates(
                document_id=document_id,
                min_similarity=min_similarity,
            )
        else:
            # Get suggestions for all documents
            from palimpsesto.db.models import DocumentVersion

            # Get all unique document IDs
            stmt = select(DocumentVersion.document_id).distinct()
            document_ids: list[int] = list((await db.execute(stmt)).scalars().all())

            all_candidates = []
            for doc_id in document_ids:
                doc_candidates = await analyzer.find_supersedes_candidates(
                    document_id=doc_id,
                    min_similarity=min_similarity,
                )
                all_candidates.extend(doc_candidates)

            candidates = all_candidates

        # Convert to response schema
        response_candidates = [SupersedesCandidate(**c) for c in candidates]

        return SupersedesResponse(
            candidates=response_candidates,
            total=len(response_candidates),
        )

    except HTTPException:
        raise  # 404 etc. must not be converted to a generic 500
    except TemporalError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as exc:
        logger.exception("Supersedes detection failed")
        raise HTTPException(status_code=500, detail="Internal server error") from exc

"""Search routes."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    SearchResponse,
    SearchResultResponse,
)
from palimpsesto.db.session import get_db
from palimpsesto.retrieval.temporal import TemporalRetriever

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=SearchResponse)
async def search(
    q: str = Query(..., min_length=1, description="Search query"),
    as_of: date | None = Query(None, description="Date for temporal filtering"),
    top_k: int = Query(10, ge=1, le=100, description="Number of results"),
    min_score: float = Query(0.3, ge=0.0, le=1.0, description="Minimum score"),
    hybrid_alpha: float = Query(0.5, ge=0.0, le=1.0, description="Hybrid weight"),
    known_as_of: datetime | None = Query(
        None, description="Knowledge-time instant (UTC); default now"
    ),
    db: AsyncSession = Depends(get_db),
) -> SearchResponse:
    """Search for relevant chunks with temporal filtering."""
    as_of = as_of or date.today()
    if known_as_of is not None and known_as_of.tzinfo is None:
        raise HTTPException(status_code=422, detail="known_as_of must be timezone-aware (UTC)")
    if known_as_of is not None and known_as_of > datetime.now(UTC):
        raise HTTPException(status_code=422, detail="known_as_of must not be in the future")

    retriever = TemporalRetriever(
        session=db,
        top_k=top_k,
        min_score=min_score,
        hybrid_alpha=hybrid_alpha,
    )

    results = await retriever.search(
        query=q,
        as_of=as_of,
        known_as_of=known_as_of,
        top_k=top_k,
        min_score=min_score,
        hybrid_alpha=hybrid_alpha,
    )

    # Convert to response schema
    response_results = [
        SearchResultResponse(
            chunk_id=r.chunk_id,
            document_id=r.document_id,
            document_title=r.document_title,
            version_id=r.version_id,
            version_no=r.version_no,
            valid_from=r.valid_from,
            valid_to=r.valid_to,
            section=r.section,
            position=r.position,
            page=r.page,
            text=r.text,
            score=r.score,
            text_source=r.text_source,
            ocr_confidence=r.ocr_confidence,
            low_confidence=r.low_confidence,
            metadata=r.metadata,
        )
        for r in results
    ]

    return SearchResponse(
        query=q,
        as_of=as_of,
        results=response_results,
        total=len(response_results),
    )

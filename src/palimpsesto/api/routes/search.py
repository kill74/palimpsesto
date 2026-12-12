"""Temporal hybrid search endpoint (``GET /search``, reader role).

Parameters arrive as query arguments (not the ``SearchRequest`` body
schema, which mirrors the same validation), so the knowledge-time
rules are re-checked here and surface as explicit 422s. Retrieval runs
on the caller's tenant-scoped session; results are already filtered
by validity at ``as_of`` and by what was known at ``known_as_of``.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    SearchResponse,
    SearchResultResponse,
)
from palimpsesto.db.session import get_db, rebind_rls_tenant
from palimpsesto.retrieval.temporal import TemporalRetriever

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=SearchResponse)
async def search(
    q: str = Query(..., min_length=1, max_length=4000, description="Search query"),
    as_of: date | None = Query(None, description="Date for temporal filtering"),
    top_k: int = Query(10, ge=1, le=100, description="Number of results"),
    min_score: float = Query(0.3, ge=0.0, le=1.0, description="Minimum score"),
    hybrid_alpha: float = Query(0.5, ge=0.0, le=1.0, description="Hybrid weight"),
    known_as_of: datetime | None = Query(
        None, description="Knowledge-time instant (UTC); default now"
    ),
    db: AsyncSession = Depends(get_db),
) -> SearchResponse:
    """Search chunks valid at ``as_of`` and known at ``known_as_of``.

    Args:
        q: Free-text query, 1..4000 chars.
        as_of: Valid-time date filter; defaults to today when omitted.
        top_k: Maximum results, 1..100 (default 10).
        min_score: Minimum hybrid score, 0..1 (default 0.3).
        hybrid_alpha: Dense/sparse blend weight, 0..1 (default 0.5);
            forwarded to the retriever both at construction and per call.
        known_as_of: Knowledge-time instant (UTC); omitted means "now".
            Must be timezone-aware and not in the future.
        db: Tenant-scoped session.

    Returns:
        Envelope echoing ``q`` and the *effective* ``as_of``, with
        ``total`` equal to the number of results returned (bounded by
        ``top_k``; not a corpus match count) -- see ``SearchResponse``.

    Raises:
        HTTPException: 422 when ``known_as_of`` is naive or future.
            Retrieval failures are not sanitized here and propagate as
            500s via FastAPI's exception handling.
    """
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

    search_kwargs: dict[str, Any] = {
        "query": q,
        "as_of": as_of,
        "known_as_of": known_as_of,
        "top_k": top_k,
        "min_score": min_score,
        "hybrid_alpha": hybrid_alpha,
    }
    if hybrid_alpha != 0:
        # Vector modes need an embedding HTTP call. Commit first: the
        # read-only transaction so far holds a pooled connection, and
        # a slow provider (30s x retries) must not pin it while
        # waiting. The commit ends the transaction-local RLS GUC, so
        # rebind it right after embedding, before any SQL runs.
        await db.commit()
        try:
            query_embedding = await retriever.embed_query(q)
        finally:
            await rebind_rls_tenant(db)
        results = await retriever.search(
            **search_kwargs,
            query_embedding=query_embedding,
            query_embedding_provided=True,
        )
    else:
        results = await retriever.search(**search_kwargs)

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

"""Supersedes *suggestions* endpoint (``GET /supersedes/suggestions``, reader).

Read-only detection: the analyzer proposes version pairs that look
like replacements, but nothing is linked or mutated here. Scoping is
all-or-one: pass ``document_id`` for that document, or omit it to scan
every document in the caller's tenant (one analyzer call per document
that has versions -- cost grows linearly with the tenant's document
count, with no pagination).

Error mapping: 404 for an unknown ``document_id`` (passed through
untouched); ``TemporalError`` becomes 400 with a fixed detail (the
analyzer wraps underlying DB/driver error text, which stays in server
logs — same sanitization as ``diff.py``); any other failure is a
generic 500.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import I64_MAX, SupersedesCandidate, SupersedesResponse
from palimpsesto.db.models import Document
from palimpsesto.db.session import get_db
from palimpsesto.temporal.analyzer import TemporalAnalyzer, TemporalError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/supersedes", tags=["supersedes"])

# Bound for the scan-all form: one analyzer call (loading every chunk
# text of the document) per document, sequentially, on one connection.
_MAX_SCAN_DOCUMENTS = 100


@router.get("/suggestions", response_model=SupersedesResponse)
async def get_supersedes_suggestions(
    document_id: int | None = Query(None, ge=1, le=I64_MAX, description="Document ID to analyze"),
    min_similarity: float = Query(0.5, ge=0.0, le=1.0, description="Minimum similarity"),
    db: AsyncSession = Depends(get_db),
) -> SupersedesResponse:
    """Find candidate supersessions for one document or the whole tenant.

    Args:
        document_id: When truthy, only this document is analyzed
            (404 when it does not exist in this tenant). When omitted
            (or falsy), every distinct document id found in
            ``document_versions`` is analyzed in turn.
        min_similarity: Detector floor, 0..1 (default 0.5); candidates
            below it are excluded by the analyzer.
        db: Tenant-scoped session.

    Returns:
        All candidates found, with ``total`` equal to their count.
        Analyzer candidate dicts are splatted directly into
        ``SupersedesCandidate`` -- a shape change in the analyzer
        surfaces here as a validation/500 error, not a silent drop.

    Raises:
        HTTPException: 404 ``Document not found``; 400 with a fixed
            detail on ``TemporalError`` (underlying text logged
            server-side only); 500 generic on any other failure
            (logged server-side).
    """
    analyzer = TemporalAnalyzer(db)

    try:
        if document_id is not None:
            result = await db.execute(select(Document).where(Document.id == document_id))
            document = result.scalar_one_or_none()
            if not document:
                raise HTTPException(status_code=404, detail="Document not found")

            candidates = await analyzer.find_supersedes_candidates(
                document_id=document_id,
                min_similarity=min_similarity,
            )
        else:
            from palimpsesto.db.models import DocumentVersion

            stmt = (
                select(DocumentVersion.document_id)
                .distinct()
                .order_by(DocumentVersion.document_id)
                .limit(_MAX_SCAN_DOCUMENTS)
            )
            document_ids: list[int] = list((await db.execute(stmt)).scalars().all())
            if len(document_ids) >= _MAX_SCAN_DOCUMENTS:
                logger.warning(
                    "supersedes scan-all capped at %s documents; pass document_id to scope",
                    _MAX_SCAN_DOCUMENTS,
                )

            all_candidates = []
            for doc_id in document_ids:
                doc_candidates = await analyzer.find_supersedes_candidates(
                    document_id=doc_id,
                    min_similarity=min_similarity,
                )
                all_candidates.extend(doc_candidates)

            candidates = all_candidates

        response_candidates = [SupersedesCandidate(**c) for c in candidates]

        return SupersedesResponse(
            candidates=response_candidates,
            total=len(response_candidates),
        )

    except HTTPException:
        raise  # Deliberate statuses (404) must not become generic 500s.
    except TemporalError as e:
        # Analyzer wraps underlying DB/driver errors into TemporalError
        # text; return a fixed message (details stay in server logs).
        # A DB/driver cause is a backend failure (503), not a 400.
        logger.exception("Supersedes detection failed")
        cause: BaseException | None = e
        while cause is not None:
            if isinstance(cause, SQLAlchemyError):
                raise HTTPException(status_code=503, detail="supersedes backend unavailable") from e
            cause = cause.__cause__ or cause.__context__
        raise HTTPException(status_code=400, detail="supersedes detection failed") from e
    except Exception as exc:
        logger.exception("Supersedes detection failed")
        if isinstance(exc, SQLAlchemyError):
            raise HTTPException(status_code=503, detail="supersedes backend unavailable") from exc
        raise HTTPException(status_code=500, detail="Internal server error") from exc

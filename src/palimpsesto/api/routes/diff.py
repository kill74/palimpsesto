"""Version-to-version diff endpoint (``GET``/``POST /diff``, reader role).

GET takes ``doc``/``from_version``/``to_version`` as query parameters;
POST takes the equivalent ``DiffRequest`` body and delegates to the
same handler, so both spellings share resolution, analysis, and error
semantics exactly. Version numbers are resolved to rows inside the
caller's tenant before the temporal analyzer runs.

Error mapping is sanitized (contrast ``supersedes.py``): a missing
version is 404 (passed through untouched), an analyzer failure is 400
with the fixed detail ``"diff failed"`` (the analyzer wraps DB/driver
errors into ``TemporalError`` text that must not reach the client --
full detail is logged server-side), and anything else is a generic
500 ``Internal server error``.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    I64_MAX,
    ChangeResponse,
    DiffRequest,
    DiffResponse,
    VersionResponse,
)
from palimpsesto.db.session import get_db
from palimpsesto.temporal.analyzer import TemporalAnalyzer, TemporalError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/diff", tags=["diff"])


@router.get("", response_model=DiffResponse)
async def diff(
    doc: int = Query(..., ge=1, le=I64_MAX, description="Document ID"),
    from_version: int = Query(..., ge=1, le=I64_MAX, description="From version number"),
    to_version: int = Query(..., ge=1, le=I64_MAX, description="To version number"),
    db: AsyncSession = Depends(get_db),
) -> DiffResponse:
    """Compare two versions of one document and return aligned changes.

    Args:
        doc: Document id whose versions are compared.
        from_version: Earlier version *number* (not row id).
        to_version: Later version *number* (not row id).
        db: Tenant-scoped session used for both lookups and analysis.

    Returns:
        Both version projections, the aligned change list (with
        best-effort NLI fields), a summary, and ``alignment_mode``
        borrowed from the first change -- or ``"semantic"`` when the
        diff is empty and there is no first change.

    Raises:
        HTTPException: 404 ``Version not found`` when either number is
            absent for this document/tenant; 400 with fixed detail
            ``diff failed`` on ``TemporalError`` (sanitized -- see the
            module docstring); 500 ``Internal server error`` on any
            other failure. The 404 is re-raised untouched by the
            generic handlers below it.
    """
    try:
        from sqlalchemy import select

        from palimpsesto.db.models import DocumentVersion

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

        analyzer = TemporalAnalyzer(db)
        diff_result = await analyzer.diff_versions(
            version_id_a=version_a.id,
            version_id_b=version_b.id,
        )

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
        raise  # Deliberate statuses (404) must not become generic 500s.
    except TemporalError as e:
        # Fixed detail: TemporalError text can embed DB/driver errors.
        # A DB/driver cause is a backend failure (503, like ingestion),
        # not a client-caused 400 -- inspect the chained cause.
        logger.exception("Diff failed")
        cause: BaseException | None = e
        while cause is not None:
            if isinstance(cause, SQLAlchemyError):
                raise HTTPException(status_code=503, detail="diff backend unavailable") from e
            cause = cause.__cause__ or cause.__context__
        raise HTTPException(status_code=400, detail="diff failed") from e
    except Exception as exc:
        logger.exception("Diff failed")
        if isinstance(exc, SQLAlchemyError):
            raise HTTPException(status_code=503, detail="diff backend unavailable") from exc
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.post("", response_model=DiffResponse)
async def diff_post(
    request: DiffRequest,
    db: AsyncSession = Depends(get_db),
) -> DiffResponse:
    """Compare two document versions via the POST (body) spelling.

    Args:
        request: Document id and from/to version numbers.
        db: Tenant-scoped session.

    Returns:
        Exactly what ``GET /diff`` returns for the same triple (this
        handler is a pure delegation); raises the same 404/400/500
        HTTPExceptions from there.
    """
    return await diff(
        doc=request.document_id,
        from_version=request.from_version,
        to_version=request.to_version,
        db=db,
    )

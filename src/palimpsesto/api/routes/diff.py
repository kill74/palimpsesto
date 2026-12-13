"""Version-to-version diff endpoint (``GET``/``POST /diff``, reader role).

GET takes ``doc``/``from_version``/``to_version`` as query parameters;
POST takes the equivalent ``DiffRequest`` body and delegates to the
same handler, so both spellings share resolution, analysis, and error
semantics exactly. Version numbers are resolved to rows inside the
caller's tenant before the temporal analyzer runs.

An omitted ``known_as_of`` preserves the legacy resolution (by
document + version number alone). When supplied, both resolutions
additionally require the version to have been *believed* at that
instant -- ``known_from <= T AND (known_to IS NULL OR T < known_to)``
-- so a version not believed at ``T`` is indistinguishable from an
absent one (404). See ``docs/adr/0003-known-as-of-reads.md``.

Error mapping is sanitized (contrast ``supersedes.py``): a missing
version is 404 (passed through untouched), an analyzer failure is 400
with the fixed detail ``"diff failed"`` (the analyzer wraps DB/driver
errors into ``TemporalError`` text that must not reach the client --
full detail is logged server-side), and anything else is a generic
500 ``Internal server error``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Select, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    I64_MAX,
    ChangeResponse,
    DiffRequest,
    DiffResponse,
    VersionResponse,
    _validate_known_as_of,
)
from palimpsesto.db.models import DocumentVersion
from palimpsesto.db.session import get_db
from palimpsesto.temporal.analyzer import TemporalAnalyzer, TemporalError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/diff", tags=["diff"])


def _version_select(
    doc: int, version_no: int, known_as_of: datetime | None
) -> Select[DocumentVersion]:
    """Build the version-resolution query for one document/version number.

    Args:
        doc: Owning document id.
        version_no: Version *number* (not row id) to resolve.
        known_as_of: When supplied, restrict the row to versions
            believed at that instant (``known_from <= T`` and
            ``known_to`` either open or strictly after ``T``). When
            None, no knowledge-time condition is added (legacy
            resolution).

    Returns:
        A select over ``DocumentVersion`` matching the document,
        number, and (when given) belief interval covering
        ``known_as_of``.
    """
    stmt = select(DocumentVersion).where(
        DocumentVersion.document_id == doc,
        DocumentVersion.version_no == version_no,
    )
    if known_as_of is not None:
        stmt = stmt.where(
            DocumentVersion.known_from <= known_as_of,
            or_(
                DocumentVersion.known_to.is_(None),
                known_as_of < DocumentVersion.known_to,
            ),
        )
    return stmt


@router.get("", response_model=DiffResponse)
async def diff(
    doc: int = Query(..., ge=1, le=I64_MAX, description="Document ID"),
    from_version: int = Query(..., ge=1, le=I64_MAX, description="From version number"),
    to_version: int = Query(..., ge=1, le=I64_MAX, description="To version number"),
    known_as_of: Annotated[
        datetime | None,
        Query(
            description=(
                "Knowledge-time instant (UTC); omitted = legacy resolution, "
                "supplied = both versions must have been believed then"
            ),
        ),
    ] = None,
    db: AsyncSession = Depends(get_db),
) -> DiffResponse:
    """Compare two versions of one document and return aligned changes.

    Args:
        doc: Document id whose versions are compared.
        from_version: Earlier version *number* (not row id).
        to_version: Later version *number* (not row id).
        known_as_of: Knowledge-time instant (UTC). Omitted (None)
            keeps the legacy resolution by document + version number
            alone; supplied, both versions must additionally have
            been believed at that instant (see ``_version_select``).
            Must be timezone-aware and not in the future.
        db: Tenant-scoped session used for both lookups and analysis.

    Returns:
        Both version projections, the aligned change list (with
        best-effort NLI fields), a summary, and ``alignment_mode``
        borrowed from the first change -- or ``"semantic"`` when the
        diff is empty and there is no first change.

    Raises:
        HTTPException: 422 when ``known_as_of`` is naive or future;
            404 ``Version not found`` when either number is absent
            for this document/tenant -- or, with ``known_as_of``
            supplied, was not believed at that instant; 400 with fixed
            detail ``diff failed`` on ``TemporalError`` (sanitized --
            see the module docstring); 500 ``Internal server error``
            on any other failure. The 404/422 are re-raised untouched
            by the generic handlers below it.
    """
    try:
        try:
            _validate_known_as_of(known_as_of)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        result = await db.execute(_version_select(doc, from_version, known_as_of))
        version_a = result.scalar_one_or_none()

        result = await db.execute(_version_select(doc, to_version, known_as_of))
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
        request: Document id, from/to version numbers, and the
            optional ``known_as_of`` (validated by ``DiffRequest``;
            omitted keeps the legacy resolution).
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
        known_as_of=request.known_as_of,
        db=db,
    )

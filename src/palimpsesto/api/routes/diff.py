"""Version-to-version diff endpoint (``GET``/``POST /diff``, reader role).

GET takes ``doc`` plus a selection as query parameters; POST takes
the equivalent ``DiffRequest`` body and delegates to the same
handler, so both spellings share resolution, analysis, and error
semantics exactly. The selection is exactly one complete pair:
``from_version``/``to_version`` (version numbers) or
``as_of_a``/``as_of_b`` (valid-time dates resolved to the version in
force on each date). Selections are resolved to rows inside the
caller's tenant before the temporal analyzer runs.

An omitted ``known_as_of`` preserves the legacy resolution (by
document + version number, or by valid-time date alone). When
supplied, both resolutions additionally require the version to have
been *believed* at that instant -- ``known_from <= T AND (known_to
IS NULL OR T < known_to)`` -- so a version not believed at ``T`` is
indistinguishable from an absent one (404). See
``docs/adr/0003-known-as-of-reads.md`` (including its date-mode
addendum).

Error mapping is sanitized (contrast ``supersedes.py``): a missing
version is 404 (passed through untouched), an analyzer failure is 400
with the fixed detail ``"diff failed"`` (the analyzer wraps DB/driver
errors into ``TemporalError`` text that must not reach the client --
full detail is logged server-side), and anything else is a generic
500 ``Internal server error``.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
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
from palimpsesto.db.models import DocumentVersion, VersionStatus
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


async def _resolve_version_at_date(
    db: AsyncSession,
    doc_id: int,
    as_of: date,
    known_as_of: datetime | None,
) -> DocumentVersion:
    """Resolve the version in force on a valid-time date for one document.

    Rows match when their half-open valid interval covers ``as_of``
    (``valid_from <= as_of AND (valid_to IS NULL OR as_of < valid_to)``)
    and the row is not currently revoked (``status != 'revogada'`` --
    date resolution never returns a revoked version; explicit version
    numbers remain diffable). When ``known_as_of`` is supplied the row
    must additionally have been believed at that instant
    (``known_from <= T AND (known_to IS NULL OR T < known_to)``).
    Overlapping windows (possible on ``create_all`` databases, which
    lack the PostgreSQL current-belief exclusion constraint) are
    tie-broken deterministically: latest ``valid_from`` first, then
    latest ``version_no``.

    Args:
        db: Tenant-scoped session.
        doc_id: Owning document id.
        as_of: Valid-time date to resolve.
        known_as_of: When supplied, restrict the row to versions
            believed at that instant. When None, only valid time and
            current status apply.

    Returns:
        The single resolved ``DocumentVersion`` row.

    Raises:
        HTTPException: 404 ``No version valid at the requested date``
            when no row covers ``as_of`` (or, with ``known_as_of``
            supplied, no covering row was believed then).
    """
    stmt = (
        select(DocumentVersion)
        .where(
            DocumentVersion.document_id == doc_id,
            DocumentVersion.valid_from <= as_of,
            or_(
                DocumentVersion.valid_to.is_(None),
                as_of < DocumentVersion.valid_to,
            ),
            DocumentVersion.status != VersionStatus.REVOGADA,
        )
        .order_by(
            DocumentVersion.valid_from.desc(),
            DocumentVersion.version_no.desc(),
        )
        .limit(1)
    )
    if known_as_of is not None:
        stmt = stmt.where(
            DocumentVersion.known_from <= known_as_of,
            or_(
                DocumentVersion.known_to.is_(None),
                known_as_of < DocumentVersion.known_to,
            ),
        )
    result = await db.execute(stmt)
    version = result.scalar_one_or_none()
    if version is None:
        raise HTTPException(
            status_code=404,
            detail="No version valid at the requested date",
        )
    return version


@router.get("", response_model=DiffResponse)
async def diff(
    doc: int = Query(..., ge=1, le=I64_MAX, description="Document ID"),
    from_version: Annotated[
        int | None,
        Query(ge=1, le=I64_MAX, description="From version number"),
    ] = None,
    to_version: Annotated[
        int | None,
        Query(ge=1, le=I64_MAX, description="To version number"),
    ] = None,
    # known_as_of keeps its pre-date-mode position so existing
    # positional direct calls (doc, from, to, known_as_of, db) still
    # bind correctly; the new date parameters follow it.
    known_as_of: Annotated[
        datetime | None,
        Query(
            description=(
                "Knowledge-time instant (UTC); omitted = legacy resolution, "
                "supplied = both versions must have been believed then"
            ),
        ),
    ] = None,
    as_of_a: Annotated[
        date | None,
        Query(
            description=(
                "Valid-time date resolving the 'from' version; "
                "must be supplied together with as_of_b, and not with "
                "from_version/to_version"
            ),
        ),
    ] = None,
    as_of_b: Annotated[
        date | None,
        Query(
            description=(
                "Valid-time date resolving the 'to' version; "
                "must be supplied together with as_of_a, and not with "
                "from_version/to_version"
            ),
        ),
    ] = None,
    db: AsyncSession = Depends(get_db),
) -> DiffResponse:
    """Compare two versions of one document and return aligned changes.

    Args:
        doc: Document id whose versions are compared.
        from_version: Earlier version *number* (not row id). Must be
            supplied together with ``to_version`` (version-number
            mode) and not with the ``as_of`` dates.
        to_version: Later version *number* (not row id). Must be
            supplied together with ``from_version`` and not with the
            ``as_of`` dates.
        known_as_of: Knowledge-time instant (UTC). Omitted (None)
            keeps the legacy resolution (by version number, or by
            valid-time date in date mode); supplied, both versions
            must additionally have been believed at that instant (see
            ``_version_select`` / ``_resolve_version_at_date``). Must
            be timezone-aware and not in the future.
        as_of_a: Valid-time date resolving the "from" version (see
            ``_resolve_version_at_date``). Must be supplied together
            with ``as_of_b`` (date mode) and not with the version
            numbers.
        as_of_b: Valid-time date resolving the "to" version. Must be
            supplied together with ``as_of_a`` and not with the
            version numbers.
        db: Tenant-scoped session used for both lookups and analysis.

    Returns:
        Both version projections, the aligned change list (with
        best-effort NLI fields), a summary, and ``alignment_mode``
        borrowed from the first change -- or ``"semantic"`` when the
        diff is empty and there is no first change.

    Raises:
        HTTPException: 422 when ``known_as_of`` is naive or future, or
            when the selection is invalid (both pairs complete, half
            a pair, or neither pair -- see the branches below); 404
            ``Version not found`` when either number is absent for
            this document/tenant -- or, with ``known_as_of`` supplied,
            was not believed at that instant -- and 404 ``No version
            valid at the requested date`` in date mode when no
            non-revoked version covers a date; 400 with fixed detail
            ``diff failed`` on ``TemporalError`` (sanitized -- see the
            module docstring); 500 ``Internal server error`` on any
            other failure. The 404/422 are re-raised untouched by the
            generic handlers below it.
    """
    try:
        try:
            _validate_known_as_of(known_as_of)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        # Selection validation is woven into the branch guards so each
        # 422 is reachable (and the selected pair is narrowed to
        # non-None): a complete version pair with any complete/half
        # date pair, a complete date pair with half a version pair,
        # and finally the half/neither cases are all rejected here.
        version_a: DocumentVersion
        version_b: DocumentVersion
        if from_version is not None and to_version is not None:
            if as_of_a is not None and as_of_b is not None:
                raise HTTPException(
                    status_code=422,
                    detail="provide either version numbers or as_of dates, not both",
                )
            if (as_of_a is None) != (as_of_b is None):
                raise HTTPException(
                    status_code=422,
                    detail="as_of_a and as_of_b must be provided together",
                )
            result = await db.execute(_version_select(doc, from_version, known_as_of))
            found_a = result.scalar_one_or_none()

            result = await db.execute(_version_select(doc, to_version, known_as_of))
            found_b = result.scalar_one_or_none()

            if not found_a or not found_b:
                raise HTTPException(
                    status_code=404,
                    detail="Version not found",
                )
            version_a, version_b = found_a, found_b
        elif as_of_a is not None and as_of_b is not None:
            if (from_version is None) != (to_version is None):
                raise HTTPException(
                    status_code=422,
                    detail="from_version and to_version must be provided together",
                )
            version_a = await _resolve_version_at_date(db, doc, as_of_a, known_as_of)
            version_b = await _resolve_version_at_date(db, doc, as_of_b, known_as_of)
        elif from_version is not None or to_version is not None:
            raise HTTPException(
                status_code=422,
                detail="from_version and to_version must be provided together",
            )
        elif as_of_a is not None or as_of_b is not None:
            raise HTTPException(
                status_code=422,
                detail="as_of_a and as_of_b must be provided together",
            )
        else:
            raise HTTPException(
                status_code=422,
                detail="provide from_version/to_version or as_of_a/as_of_b",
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
        request: Document id, the version-number or ``as_of`` date
            pair, and the optional ``known_as_of`` (validated by
            ``DiffRequest``; omitted keeps the legacy resolution).
        db: Tenant-scoped session.

    Returns:
        Exactly what ``GET /diff`` returns for the same selection
        (this handler is a pure delegation); raises the same
        404/400/500 HTTPExceptions from there.
    """
    return await diff(
        doc=request.document_id,
        from_version=request.from_version,
        to_version=request.to_version,
        as_of_a=request.as_of_a,
        as_of_b=request.as_of_b,
        known_as_of=request.known_as_of,
        db=db,
    )

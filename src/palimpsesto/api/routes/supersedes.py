"""Supersedes *suggestions* endpoint (``GET /supersedes/suggestions``, reader).

Read-only detection: the analyzer proposes version pairs that look
like replacements, but nothing is linked or mutated here. Scoping is
all-or-one: pass ``document_id`` for that document, or omit it to scan
every document in the caller's tenant (one analyzer call per document
that has versions -- cost grows linearly with the tenant's document
count, with no pagination).

An omitted ``known_as_of`` keeps the legacy behavior (candidates are
returned as detected). When supplied, candidates are post-filtered in
this route: a pair survives only if *both* candidate version rows were
believed at that instant (``known_from <= T < known_to``, open upper
bound when ``known_to`` is NULL). See ADR-0003.

Error mapping: 404 for an unknown ``document_id`` (passed through
untouched); ``TemporalError`` becomes 400 with a fixed detail (the
analyzer wraps underlying DB/driver error text, which stays in server
logs — same sanitization as ``diff.py``); any other failure is a
generic 500.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    I64_MAX,
    SupersedesCandidate,
    SupersedesResponse,
    _validate_known_as_of,
)
from palimpsesto.db.models import Document, DocumentVersion
from palimpsesto.db.session import get_db
from palimpsesto.temporal.analyzer import TemporalAnalyzer, TemporalError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/supersedes", tags=["supersedes"])

# Bound for the scan-all form: one analyzer call (loading every chunk
# text of the document) per document, sequentially, on one connection.
_MAX_SCAN_DOCUMENTS = 100


def _as_utc(value: datetime) -> datetime:
    """Return ``value`` as timezone-aware UTC, treating naive as UTC.

    PostgreSQL ``TIMESTAMPTZ`` reads back aware, while SQLite (tests)
    stores the same columns naive; comparing the two kinds raises
    ``TypeError``. Knowledge-time columns are UTC by definition
    (ADR-0002), so a naive value is interpreted as UTC rather than
    rejected.

    Args:
        value: Instant from a version row's knowledge interval.

    Returns:
        The same instant, timezone-aware in UTC.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _believed_at(version: DocumentVersion, known_as_of: datetime) -> bool:
    """Return whether one version row was believed at ``known_as_of``.

    Pure predicate over the already-loaded row (unit-testable without
    a database): the knowledge interval is half-open,
    ``known_from <= T < known_to``, with ``known_to=None`` meaning
    current belief (open upper bound). Naive interval bounds (SQLite
    reads) are treated as UTC via ``_as_utc``.

    Args:
        version: Version row carrying ``known_from``/``known_to``.
        known_as_of: Knowledge-time instant to test (aware UTC).

    Returns:
        True iff the interval covers ``known_as_of``.
    """
    known_from = _as_utc(version.known_from)
    known_to = _as_utc(version.known_to) if version.known_to is not None else None
    return known_from <= known_as_of and (known_to is None or known_as_of < known_to)


def _filter_candidates_by_known_at(
    candidates: list[dict[str, Any]],
    versions_by_id: Mapping[int, DocumentVersion],
    known_as_of: datetime,
) -> list[dict[str, Any]]:
    """Keep only candidates whose *both* versions were believed at ``T``.

    Pure filter over analyzer candidate dicts (``supersedes_id`` =
    older row id, ``superseded_by_id`` = newer row id). A candidate
    whose older or newer row is missing from ``versions_by_id`` (e.g.
    deleted or outside the caller's tenant) is dropped: it cannot be
    shown to have been believed at ``T``.

    Args:
        candidates: Analyzer candidate dicts, in detection order.
        versions_by_id: Loaded version rows keyed by row id.
        known_as_of: Knowledge-time instant both rows must cover.

    Returns:
        The sub-list of ``candidates`` (order preserved) whose older
        and newer rows both satisfy ``_believed_at``.
    """
    filtered: list[dict[str, Any]] = []
    for candidate in candidates:
        older = versions_by_id.get(int(candidate["supersedes_id"]))
        newer = versions_by_id.get(int(candidate["superseded_by_id"]))
        if (
            older is not None
            and newer is not None
            and _believed_at(older, known_as_of)
            and _believed_at(newer, known_as_of)
        ):
            filtered.append(candidate)
    return filtered


@router.get("/suggestions", response_model=SupersedesResponse)
async def get_supersedes_suggestions(
    document_id: int | None = Query(None, ge=1, le=I64_MAX, description="Document ID to analyze"),
    min_similarity: float = Query(0.5, ge=0.0, le=1.0, description="Minimum similarity"),
    known_as_of: Annotated[
        datetime | None,
        Query(
            description=(
                "Knowledge-time instant (UTC); omitted = legacy, "
                "supplied = both candidate versions must have been believed then"
            ),
        ),
    ] = None,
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
        known_as_of: Knowledge-time instant (UTC). Omitted (None)
            keeps the legacy behavior (all detected candidates); when
            supplied, a candidate is kept only if both candidate
            version rows were believed at that instant (post-filtered
            here, after detection). Must be timezone-aware and not in
            the future.
        db: Tenant-scoped session.

    Returns:
        All candidates found (after the optional ``known_as_of``
        post-filter), with ``total`` equal to their count. Analyzer
        candidate dicts are splatted directly into
        ``SupersedesCandidate`` -- a shape change in the analyzer
        surfaces here as a validation/500 error, not a silent drop.

    Raises:
        HTTPException: 422 when ``known_as_of`` is naive or future;
            404 ``Document not found``; 400 with a fixed detail on
            ``TemporalError`` (underlying text logged server-side
            only); 500 generic on any other failure (logged
            server-side).
    """
    try:
        _validate_known_as_of(known_as_of)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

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

        if known_as_of is not None and candidates:
            candidate_ids = {int(c["supersedes_id"]) for c in candidates} | {
                int(c["superseded_by_id"]) for c in candidates
            }
            rows = (
                (
                    await db.execute(
                        select(DocumentVersion).where(DocumentVersion.id.in_(candidate_ids))
                    )
                )
                .scalars()
                .all()
            )
            versions_by_id = {row.id: row for row in rows}
            candidates = _filter_candidates_by_known_at(candidates, versions_by_id, known_as_of)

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

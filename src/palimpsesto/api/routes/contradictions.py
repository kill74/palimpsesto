"""Contradiction review queue: list/read (reader), transition (editor), delete (admin).

Rows are scoped to the caller's tenant by ``get_db``. The list route
also accepts ``known_as_of``: supplied, it returns only rows detected
by that instant (``created_at <= T``); omitted, behavior is legacy
(unfiltered by knowledge time) -- see ADR-0003. Review follows a
strict state machine (``pendente`` -> ``confirmada``/``rejeitada`` ->
``resolvida``): an invalid *value* is a 400/422, an invalid
*transition* is a 409, and a missing row is a 404. Successful reviews
stamp ``reviewed_by`` from the authenticated principal (never the
client-supplied value) and a server-side UTC ``reviewed_at``; the
transition itself is a compare-and-swap on the status just read.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi import Path as APIPath
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    I64_MAX,
    ContradictionListResponse,
    ContradictionResponse,
    ContradictionUpdate,
    _validate_known_as_of,
)
from palimpsesto.db.models import Contradiction, ContradictionStatus
from palimpsesto.db.session import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/contradictions", tags=["contradictions"])


@router.get("", response_model=ContradictionListResponse)
async def list_contradictions(
    status: str | None = Query(None, description="Filter by status"),
    as_of: date | None = Query(None, description="Filter contradictions at a date (as_of)"),
    known_as_of: Annotated[
        datetime | None,
        Query(
            description=(
                "Knowledge-time instant (UTC); omitted = unfiltered, "
                "supplied = only rows detected by then (created_at <= T)"
            ),
        ),
    ] = None,
    skip: int = Query(0, ge=0, le=I64_MAX, description="Skip count"),
    limit: int = Query(100, ge=1, le=1000, description="Limit count"),
    db: AsyncSession = Depends(get_db),
) -> ContradictionListResponse:
    """List contradictions newest-first, with optional filters.

    Args:
        status: Lifecycle value filter; an unknown value is a 400
            (echoing the value), not an empty result.
        as_of: Date filter matching rows dated exactly ``as_of`` *and*
            rows with no ``as_of`` date at all (undated contradictions
            are treated as date-agnostic and match every date).
        known_as_of: Knowledge-time instant (UTC). Omitted (None)
            leaves the listing unfiltered by knowledge time (legacy
            behavior); supplied, only rows *detected* by that instant
            are returned (``created_at <= T``). Must be timezone-aware
            and not in the future.
        skip: Pagination offset (>= 0).
        limit: Page size, 1..1000 (default 100).
        db: Tenant-scoped session.

    Returns:
        The page plus ``total``: the count of rows matching the filters
        *before* pagination, so clients can render page controls.
        Ordering is ``created_at`` descending.

    Raises:
        HTTPException: 422 when ``known_as_of`` is naive or future;
            400 on an unrecognized ``status`` value.
    """
    try:
        _validate_known_as_of(known_as_of)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    filters = []
    if status:
        try:
            status_enum = ContradictionStatus(status)
            filters.append(Contradiction.status == status_enum)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid status: {status}",
            ) from exc

    if as_of is not None:
        filters.append((Contradiction.as_of.is_(None)) | (Contradiction.as_of == as_of))

    if known_as_of is not None:
        filters.append(Contradiction.created_at <= known_as_of)

    query = select(Contradiction).where(*filters)

    from sqlalchemy import func

    # Count with a column-select over the SAME filters: the ORM tenant
    # listener scopes entity/column selects, but a `func.count()` over
    # a subquery carries no entity in its column descriptions and was
    # counted across ALL tenants (wrong totals + cross-tenant leak on
    # non-RLS backends). Total stays pre-pagination by design.
    count_query = select(func.count(Contradiction.id)).where(*filters)
    total = (await db.execute(count_query)).scalar()

    result = await db.execute(
        query.offset(skip)
        .limit(limit)
        .order_by(Contradiction.created_at.desc(), Contradiction.id.desc())
    )
    contradictions = result.scalars().all()

    return ContradictionListResponse(
        contradictions=[ContradictionResponse.model_validate(c) for c in contradictions],
        total=total or 0,
    )


@router.get("/{contradiction_id}", response_model=ContradictionResponse)
async def get_contradiction(
    contradiction_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    db: AsyncSession = Depends(get_db),
) -> Contradiction:
    """Fetch one contradiction by id within the caller's tenant.

    Args:
        contradiction_id: Contradiction primary key.
        db: Tenant-scoped session.

    Returns:
        The contradiction (projected by ``response_model``).

    Raises:
        HTTPException: 404 ``Contradiction not found`` when absent.
    """
    result = await db.execute(select(Contradiction).where(Contradiction.id == contradiction_id))
    contradiction = result.scalar_one_or_none()

    if not contradiction:
        raise HTTPException(status_code=404, detail="Contradiction not found")

    return contradiction


@router.patch("/{contradiction_id}", response_model=ContradictionResponse)
async def update_contradiction(
    contradiction_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    update: ContradictionUpdate,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
) -> Contradiction:
    """Transition a contradiction's lifecycle status (editor role).

    Args:
        contradiction_id: Contradiction to review.
        update: Desired ``status`` (schema-restricted to the lifecycle
            values). Its ``reviewed_by`` field is ignored: attribution
            always comes from the authenticated principal.
        http_request: Current request, carrying the principal.
        db: Tenant-scoped session.

    Returns:
        The updated contradiction after flush/refresh (projected by
        ``response_model``); committed by the ``get_db`` session.

    Raises:
        HTTPException: 404 when absent; 400 on an unrecognized status
            value (defense in depth behind the schema pattern); 409
            with the state-machine message when the transition from
            the current status is illegal (e.g. re-reviewing a resolved
            contradiction), or when a concurrent review moved the row
            first (compare-and-swap on the status just read).
    """
    result = await db.execute(select(Contradiction).where(Contradiction.id == contradiction_id))
    contradiction = result.scalar_one_or_none()

    if not contradiction:
        raise HTTPException(status_code=404, detail="Contradiction not found")

    try:
        new_status = ContradictionStatus(update.status)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status: {update.status}",
        ) from exc

    from palimpsesto.contradictions.states import InvalidTransitionError, assert_transition

    try:
        assert_transition(contradiction.status, new_status)
    except InvalidTransitionError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e

    if new_status == contradiction.status:
        # Idempotent replay: return the row WITHOUT restamping
        # reviewed_by/reviewed_at (a second editor must not overwrite
        # the original reviewer's attribution).
        return contradiction

    principal = getattr(http_request.state, "principal", None)
    actor = str(getattr(principal, "subject", None) or "unknown")
    from datetime import datetime

    from sqlalchemy import update as sa_update

    reviewed_at = datetime.now(UTC)
    # Compare-and-swap: only transition the exact status just read, so
    # two concurrent reviews cannot both pass the state-machine check
    # and silently overwrite each other (last commit used to win).
    cas = await db.execute(
        sa_update(Contradiction)
        .where(
            Contradiction.id == contradiction_id,
            Contradiction.status == contradiction.status,
        )
        .values(
            status=new_status,
            reviewed_by=actor[:255],
            reviewed_at=reviewed_at,
        )
    )
    if getattr(cas, "rowcount", 0) == 0:
        raise HTTPException(
            status_code=409, detail="contradiction status changed concurrently; retry"
        )

    contradiction.status = new_status
    contradiction.reviewed_by = actor[:255]
    contradiction.reviewed_at = reviewed_at

    await db.flush()
    await db.refresh(contradiction)

    return contradiction


@router.delete("/{contradiction_id}", status_code=204)
async def delete_contradiction(
    contradiction_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    db: AsyncSession = Depends(get_db),
) -> None:
    """Hard-delete one contradiction in the caller's tenant (admin only).

    Args:
        contradiction_id: Contradiction to delete.
        db: Tenant-scoped session; the delete is flushed here and
            committed by ``get_db`` on clean exit.

    Raises:
        HTTPException: 404 ``Contradiction not found`` when absent.
            Returns 204 with an empty body on success.
    """
    result = await db.execute(select(Contradiction).where(Contradiction.id == contradiction_id))
    contradiction = result.scalar_one_or_none()

    if not contradiction:
        raise HTTPException(status_code=404, detail="Contradiction not found")

    await db.delete(contradiction)
    await db.flush()

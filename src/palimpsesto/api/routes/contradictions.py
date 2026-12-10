"""Contradiction review queue: list/read (reader), transition (editor), delete (admin).

Rows are scoped to the caller's tenant by ``get_db``. Review follows a
strict state machine (``pendente`` -> ``confirmada``/``rejeitada`` ->
``resolvida``): an invalid *value* is a 400/422, an invalid
*transition* is a 409, and a missing row is a 404. Successful reviews
stamp ``reviewed_by`` (as supplied by the client) and a server-side
UTC ``reviewed_at``.
"""

from __future__ import annotations

import logging
from datetime import UTC, date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    ContradictionListResponse,
    ContradictionResponse,
    ContradictionUpdate,
)
from palimpsesto.db.models import Contradiction, ContradictionStatus
from palimpsesto.db.session import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/contradictions", tags=["contradictions"])


@router.get("", response_model=ContradictionListResponse)
async def list_contradictions(
    status: str | None = Query(None, description="Filter by status"),
    as_of: date | None = Query(None, description="Filter contradictions at a date (as_of)"),
    skip: int = Query(0, ge=0, description="Skip count"),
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
        skip: Pagination offset (>= 0).
        limit: Page size, 1..1000 (default 100).
        db: Tenant-scoped session.

    Returns:
        The page plus ``total``: the count of rows matching the filters
        *before* pagination, so clients can render page controls.
        Ordering is ``created_at`` descending.

    Raises:
        HTTPException: 400 on an unrecognized ``status`` value.
    """
    query = select(Contradiction)

    if status:
        try:
            status_enum = ContradictionStatus(status)
            query = query.where(Contradiction.status == status_enum)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid status: {status}",
            ) from exc

    if as_of is not None:
        query = query.where((Contradiction.as_of.is_(None)) | (Contradiction.as_of == as_of))

    from sqlalchemy import func

    # Count over the filtered subquery: total is pre-pagination by design.
    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar()

    result = await db.execute(
        query.offset(skip).limit(limit).order_by(Contradiction.created_at.desc())
    )
    contradictions = result.scalars().all()

    return ContradictionListResponse(
        contradictions=[ContradictionResponse.model_validate(c) for c in contradictions],
        total=total or 0,
    )


@router.get("/{contradiction_id}", response_model=ContradictionResponse)
async def get_contradiction(
    contradiction_id: int,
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
    contradiction_id: int,
    update: ContradictionUpdate,
    db: AsyncSession = Depends(get_db),
) -> Contradiction:
    """Transition a contradiction's lifecycle status (editor role).

    Args:
        contradiction_id: Contradiction to review.
        update: Desired ``status`` (schema-restricted to the lifecycle
            values) and optional ``reviewed_by`` attribution, stored
            verbatim. ``reviewed_at`` is always stamped server-side
            (UTC now); clients cannot backdate a review.
        db: Tenant-scoped session.

    Returns:
        The updated contradiction after flush/refresh (projected by
        ``response_model``); committed by the ``get_db`` session.

    Raises:
        HTTPException: 404 when absent; 400 on an unrecognized status
            value (defense in depth behind the schema pattern); 409
            with the state-machine message when the transition from
            the current status is illegal (e.g. re-reviewing a resolved
            contradiction).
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

    contradiction.status = new_status
    contradiction.reviewed_by = update.reviewed_by
    from datetime import datetime

    contradiction.reviewed_at = datetime.now(UTC)

    await db.flush()
    await db.refresh(contradiction)

    return contradiction


@router.delete("/{contradiction_id}", status_code=204)
async def delete_contradiction(
    contradiction_id: int,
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

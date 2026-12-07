"""Contradiction routes."""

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
    """List contradictions with optional status filter."""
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

    # Get total count
    from sqlalchemy import func

    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar()

    # Get results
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
    """Get a specific contradiction by ID."""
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
    """Update contradiction status."""
    result = await db.execute(select(Contradiction).where(Contradiction.id == contradiction_id))
    contradiction = result.scalar_one_or_none()

    if not contradiction:
        raise HTTPException(status_code=404, detail="Contradiction not found")

    # Update status with state-machine validation (invalid transition = error)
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
    """Delete a contradiction."""
    result = await db.execute(select(Contradiction).where(Contradiction.id == contradiction_id))
    contradiction = result.scalar_one_or_none()

    if not contradiction:
        raise HTTPException(status_code=404, detail="Contradiction not found")

    await db.delete(contradiction)
    await db.flush()

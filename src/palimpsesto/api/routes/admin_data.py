"""Admin-only data-lifecycle routes: export, erase, retention (admin role).

Safety model, in layers (each layer alone is insufficient):

1. RBAC: every route requires ``admin`` (registry in ``api/rbac.py``;
   failure is 403 before this code runs).
2. Tenant binding (``_enforce_tenant``): in every mode the body tenant
   must equal the principal's tenant, because the session is bound to
   the principal's tenant while the lifecycle queries are Core table
   selects/deletes that the ORM tenant listener does not rewrite --
   they rely on RLS, and a guard must not depend on RLS alone.
3. Dry-run by default: erase/retention change nothing and write no
   audit entry unless ``dry_run=false`` *and* the exact confirmation
   token is supplied -- ``ERASE <tenant>``, ``ERASE <tenant> <doc_id>``,
   or ``RETENTION <tenant> <older_than_days>``. A mismatch is a 400
   whose detail names the expected token (operator guidance, not a
   secret). Applied operations write an audit row with the actor from
   the tenant guard (OIDC subject, or ``api:admin`` in dev modes).

Export streams the tenant's rows as JSONL with a manifest header and
writes an audit entry (per-table counts) in the same transaction,
before the connection is released for streaming.

Technical controls only -- not a GDPR/compliance claim about backups,
derived stores, or downstream copies outside this database.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto import data_lifecycle
from palimpsesto.config import settings
from palimpsesto.db.session import get_db

router = APIRouter(prefix="/admin/data", tags=["admin-data"])


def _enforce_tenant(http_request: Request, tenant: str) -> str:
    """Bind an admin operation to the caller's tenant; return the audit actor.

    The lifecycle queries are Core table selects/deletes, which the ORM
    tenant listener does not rewrite -- they rely on RLS. An admin must
    therefore never name another tenant in the body, RLS or not, in ANY
    mode: the session/GUC is bound to the principal's tenant, so a
    mismatched body tenant silently returned zero rows on PostgreSQL
    (or operated cross-tenant on SQLite) instead of failing cleanly.

    Args:
        http_request: Current request, carrying the principal that
            ``auth_context`` stored on ``request.state``.
        tenant: Tenant named in the request body.

    Returns:
        The actor string for audit rows: the OIDC subject in OIDC
        mode, or the fixed ``api:admin`` otherwise (dev-mode principals
        have no per-caller identity to attribute).

    Raises:
        HTTPException: 403 ``tenant mismatch`` when OIDC mode is active
            and the body tenant differs from the principal's tenant --
            or when no principal is present at all (unreachable through
            the current wiring, where 401 fires first, but fail-closed
            so a future remount cannot silently unbind the operation).
    """
    principal = getattr(http_request.state, "principal", None)
    if principal is None:
        # Unreachable through the current router wiring (401 fires first);
        # fail closed anyway so a future remount cannot silently unbind.
        raise HTTPException(status_code=403, detail="tenant mismatch")
    # Enforced in EVERY mode: the session is bound to the principal's
    # tenant, so naming another tenant in the body either silently
    # operated cross-tenant (SQLite) or 500'd inside RLS (PostgreSQL).
    # Behavior is now identical on every backend: a clean 403.
    if tenant != principal.tenant_id:
        raise HTTPException(status_code=403, detail="tenant mismatch")
    if settings.effective_auth_mode == "oidc":
        return str(principal.subject)
    return "api:admin"


class ExportRequest(BaseModel):
    """Export payload: the single tenant to stream (1..64 chars, no confirm)."""

    tenant: str = Field(..., min_length=1, max_length=64)


class EraseRequest(BaseModel):
    """Erase payload: whole tenant, or one document when ``document_id`` is set.

    ``dry_run`` defaults to True; applying requires ``dry_run=false``
    plus ``confirm`` equal to ``ERASE <tenant>`` (tenant-wide) or
    ``ERASE <tenant> <document_id>`` (single document).
    """

    tenant: str = Field(..., min_length=1, max_length=64)
    document_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    dry_run: bool = True
    confirm: str | None = None


class RetentionRequest(BaseModel):
    """Retention payload: retire documents fully expired for ``older_than_days``.

    Only documents whose *every* version expired before the cutoff are
    candidates. ``dry_run`` defaults to True; applying requires
    ``confirm`` equal to ``RETENTION <tenant> <older_than_days>``.
    """

    tenant: str = Field(..., min_length=1, max_length=64)
    # Capped: unbounded values overflow timedelta arithmetic (500)
    # instead of a clean 422.
    older_than_days: int = Field(..., ge=0, le=36500)
    dry_run: bool = True
    confirm: str | None = None


@router.post("/export")
async def export_data(
    request: ExportRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Stream one tenant's exportable tables as JSON Lines (NDJSON).

    Args:
        request: Tenant to export (bound by ``_enforce_tenant``).
        http_request: Current request, for the tenant guard.
        db: Tenant-scoped session the export streams from.

    Returns:
        A streaming ``application/x-ndjson`` response; per-table row
        counts, total, generation time, and the SHA-256 of the exact
        body bytes travel in the ``X-Palimpsesto-Manifest`` JSON
        header, so integrity can be verified after download. The
        tenant-sized temp file is deleted when iteration finishes --
        and also when the export itself fails before streaming starts
        (where the streaming cleanup would never run). An audit entry
        with the per-table counts is written before the commit below,
        so bulk exfiltration leaves an accountability trail.

    Raises:
        BaseException: Any pre-stream failure (including the tenant
            guard's 403 ``tenant mismatch`` and export errors) is
            re-raised unchanged after temp-file cleanup.
    """
    actor = _enforce_tenant(http_request, request.tenant)
    fd, name = tempfile.mkstemp(suffix=".jsonl")
    path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            manifest = await data_lifecycle.export_tenant(db, request.tenant, handle)
        await data_lifecycle.write_audit(
            db,
            tenant=request.tenant,
            actor=actor,
            action="export",
            scope=f"tenant:{request.tenant}",
            counts={k: int(v) for k, v in dict(manifest.get("tables") or {}).items()},
            request_id=uuid4().hex,
        )
    except BaseException:
        # The streaming cleanup below only runs once iteration starts; a
        # failed export must not leave the (tenant-sized) temp file behind.
        # fdopen may itself have failed, leaving the raw fd open: close it
        # best-effort (already-closed fds raise OSError, ignored).
        with contextlib.suppress(OSError):
            os.close(fd)
        path.unlink(missing_ok=True)
        raise
    # End the transaction NOW: the temp file is complete, and holding the
    # pooled connection idle-in-transaction for the whole client download
    # would pin 1 of pool_size connections for minutes.
    await db.commit()

    def _iter() -> Iterator[bytes]:
        """Yield the temp file in 64 KiB chunks, deleting it in ``finally``.

        Yields:
            bytes: Successive chunks of the export body (empty bytes
            end the iteration sentinel-style, never yielded).
        """
        try:
            with path.open("rb") as file:
                yield from iter(lambda: file.read(65536), b"")
        finally:
            path.unlink(missing_ok=True)

    return StreamingResponse(
        _iter(),
        media_type="application/x-ndjson",
        headers={"X-Palimpsesto-Manifest": json.dumps(manifest, ensure_ascii=False)},
    )


@router.post("/erase")
async def erase_data(
    request: EraseRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Erase a tenant (or one document), dry-run unless confirmed.

    Args:
        request: Scope (tenant, optional document), ``dry_run`` flag,
            and the confirmation token. See ``EraseRequest`` for the
            exact token formats.
        http_request: Current request, for the tenant guard/audit actor.
        db: Tenant-scoped session the lifecycle core operates on.

    Returns:
        Dry-run: counts with ``applied=False``, nothing changed and no
        audit row. Applied: counts plus ``applied=True`` and the audit
        entry id; the deletion and audit commit together via ``get_db``.

    Raises:
        HTTPException: 403 ``tenant mismatch`` (guard); 400 when a
            non-dry-run call carries a missing/wrong ``confirm`` token
            (detail names the expected token -- guidance, not a secret).
    """
    actor = _enforce_tenant(http_request, request.tenant)
    request_id = uuid4().hex
    try:
        if request.document_id is not None:
            return await data_lifecycle.erase_document(
                db,
                request.tenant,
                request.document_id,
                actor=actor,
                dry_run=request.dry_run,
                confirm=request.confirm,
                request_id=request_id,
            )
        return await data_lifecycle.erase_tenant(
            db,
            request.tenant,
            actor=actor,
            dry_run=request.dry_run,
            confirm=request.confirm,
            request_id=request_id,
        )
    except ValueError as exc:
        # Token mismatch is a client error, not a 500.
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/retention")
async def apply_retention_policy(
    request: RetentionRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Retire fully expired documents older than the cutoff, if confirmed.

    Args:
        request: Tenant, ``older_than_days`` (>= 0), ``dry_run`` flag,
            and confirm token (``RETENTION <tenant> <days>`` to apply).
        http_request: Current request, for the tenant guard/audit actor.
        db: Tenant-scoped session the lifecycle core operates on.

    Returns:
        Dry-run: the candidate document ids with ``applied=False``.
        Applied: ``removed`` count, ``applied=True``, and the audit id.
        A document is only ever a candidate when it has versions and
        *all* of them expired before the cutoff (see data_lifecycle).

    Raises:
        HTTPException: 403 ``tenant mismatch`` (guard); 400 on a
            missing/wrong confirm token (detail names the expected
            token).
    """
    actor = _enforce_tenant(http_request, request.tenant)
    try:
        return await data_lifecycle.apply_retention(
            db,
            request.tenant,
            request.older_than_days,
            actor=actor,
            dry_run=request.dry_run,
            confirm=request.confirm,
            request_id=uuid4().hex,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

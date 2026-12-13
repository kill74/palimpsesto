"""Document and version CRUD plus ingestion (editor/admin by RBAC).

Every handler runs on the tenant-scoped session from ``get_db`` (bound
to ``request.state.principal`` by the auth dependency), so titles,
versions, and deletions are always relative to the caller's tenant.
The one place a handler names the tenant is ``create_version``'s
filesystem boundary: API ingest files must live under the caller's
tenant ingest root (``<data_dir>/<tenant>/incoming``), never merely
somewhere under ``<data_dir>`` -- other tenants' incoming trees and
the snapshots tree are rejected (the CLI calls the pipeline directly
with an operator-local path and is unaffected). Error mapping is uniform:
404 for a missing document/version, 409 for a duplicate title or
version number (and for a retryable concurrent-version conflict),
400 with a fixed detail for client-caused ingestion problems, and a
sanitized 503 when ingestion fails on a database error. Read handlers
return ORM objects and let
``response_model``/``from_attributes`` project them onto the schemas.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi import Path as APIPath
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    I64_MAX,
    DocumentCreate,
    DocumentResponse,
    VersionCreate,
    VersionResponse,
)
from palimpsesto.db.models import Document, DocumentVersion
from palimpsesto.db.session import get_db
from palimpsesto.ingest.pipeline import IngestionError, IngestionPipeline, VersionConflictError
from palimpsesto.ingest.states import InvalidVersionTransitionError
from palimpsesto.notifications import VERSION_CREATED, notify

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("", response_model=DocumentResponse)
async def create_document(
    document: DocumentCreate,
    db: AsyncSession = Depends(get_db),
) -> Document:
    """Create a document in the caller's tenant.

    Args:
        document: Validated payload; ``title`` must be unique in the
            tenant (checked here) and ``source_uri`` is provenance.
        db: Tenant-scoped session.

    Returns:
        The persisted document (projected by ``response_model``).

    Raises:
        HTTPException: 409 ``Document with title ... already exists``
            when the tenant already has that exact title.
    """
    result = await db.execute(select(Document).where(Document.title == document.title))
    existing = result.scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Document with title '{document.title}' already exists",
        )

    new_document = Document(
        title=document.title,
        source_uri=document.source_uri,
    )
    db.add(new_document)
    try:
        # SAVEPOINT: a concurrent create with the same title can pass the
        # check above and lose at the unique constraint here; roll back
        # only this insert and report the intended 409, not a 500.
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Document with title '{document.title}' already exists",
        ) from exc
    await db.refresh(new_document)

    return new_document


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    db: AsyncSession = Depends(get_db),
) -> Document:
    """Fetch one document by id within the caller's tenant.

    Args:
        document_id: Document primary key.
        db: Tenant-scoped session.

    Returns:
        The document (projected by ``response_model``).

    Raises:
        HTTPException: 404 ``Document not found`` when absent (a
            document in another tenant is indistinguishable from absent).
    """
    result = await db.execute(select(Document).where(Document.id == document_id))
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    return document


@router.get("", response_model=list[DocumentResponse])
async def list_documents(
    skip: int = Query(0, ge=0, le=I64_MAX),
    limit: int = Query(100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
) -> list[Document]:
    """List documents in the caller's tenant, ordered by title.

    Args:
        skip: Pagination offset (>= 0).
        limit: Page size, 1..1000 (default 100).
        db: Tenant-scoped session.

    Returns:
        The requested page (possibly empty past the end); there is no
        total-count field on this endpoint.
    """
    result = await db.execute(select(Document).offset(skip).limit(limit).order_by(Document.title))
    return list(result.scalars().all())


@router.post("/{document_id}/versions", response_model=VersionResponse)
async def create_version(
    document_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    version: VersionCreate,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
) -> DocumentVersion:
    """Ingest a file as a new immutable version of a document.

    Args:
        document_id: Owning document (must exist in this tenant).
        version: Version number (unused for this document), validity
            interval, and the server-side ``file_path`` to ingest. The
            path must resolve inside the caller's tenant ingest root
            (``<data_dir>/<tenant>/incoming``).
        http_request: Current request; ``http_request.state.principal``
            carries the caller, whose ``tenant_id`` selects that ingest
            root. Direct-call tests that pass no principal fall back to
            ``settings.default_tenant``.
        db: Tenant-scoped session handed to the ingestion pipeline.

    Returns:
        The created version row after refresh (projected by
        ``response_model``). Ingestion is synchronous within the
        request: chunks are extracted/indexed before responding.

    Raises:
        HTTPException: 404 ``Document not found``; 409 when
            ``version_no`` already exists for the document; 400 when
            the path escapes the caller's tenant ingest root, the file
            is missing, or the pipeline rejects the content
            (``IngestionError`` text is *not* passed through: the detail
            is the fixed sanitized string). Path resolution runs in
            a worker thread because it performs blocking filesystem
            work that must not stall the event loop.
    """
    result = await db.execute(select(Document).where(Document.id == document_id))
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    # Check if version number already exists
    result = await db.execute(
        select(DocumentVersion).where(
            DocumentVersion.document_id == document_id,
            DocumentVersion.version_no == version.version_no,
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Version {version.version_no} already exists for this document",
        )

    from palimpsesto.config import settings as _settings

    # The DB session is already tenant-scoped, but the filesystem ingest
    # root is tenant-partitioned too: only files staged under this
    # tenant's ``incoming`` tree may be ingested through the API.
    principal = getattr(getattr(http_request, "state", None), "principal", None)
    principal_tenant = getattr(principal, "tenant_id", None)
    tenant_id = (
        principal_tenant
        if isinstance(principal_tenant, str) and principal_tenant
        else _settings.default_tenant
    )

    file_path = await asyncio.to_thread(
        _resolve_ingest_path, version.file_path, Path(_settings.data_dir), tenant_id
    )

    try:
        pipeline = IngestionPipeline(db)
        new_version = await pipeline.ingest_document(
            file_path=file_path,
            title=document.title,
            valid_from=version.valid_from,
            valid_to=version.valid_to,
            source_uri=document.source_uri,
            version_no=version.version_no,
        )
        await db.refresh(new_version)
        await notify(
            VERSION_CREATED,
            {
                "version_id": new_version.id,
                "document_id": document_id,
                "version_no": new_version.version_no,
                "status": str(getattr(new_version.status, "value", new_version.status)),
            },
        )
        return new_version
    except VersionConflictError as e:
        # Retryable race lost in the pipeline: a 409 the caller may retry,
        # not a client-caused 400.
        raise HTTPException(
            status_code=409, detail="concurrent version change for this document; retry"
        ) from e
    except IngestionError as e:
        if isinstance(e.__cause__, SQLAlchemyError):
            # DB/driver failure: sanitized 503 (details in server logs) —
            # never echo SQL/bind text to the client as a "bad request".
            logger.exception("Ingestion failed on a database error")
            raise HTTPException(status_code=503, detail="ingestion backend unavailable") from e
        logger.warning("Ingestion rejected: %s", e)
        raise HTTPException(status_code=400, detail="failed to ingest document") from e


@router.get("/{document_id}/versions", response_model=list[VersionResponse])
async def list_versions(
    document_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    skip: int = Query(0, ge=0, le=I64_MAX),
    limit: int = Query(1000, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
) -> list[DocumentVersion]:
    """List a document's versions ordered by version number.

    Args:
        document_id: Owning document. Unlike document reads, an unknown
            id simply yields an empty page here (no existence check).
        skip: Pagination offset (>= 0).
        limit: Page size, 1..1000. The default sits *at* the cap: this
            listing was previously unbounded, and keeping the default
            at 1000 preserves practical behaviour while still bounding
            the worst-case payload.
        db: Tenant-scoped session.

    Returns:
        The requested page of versions (possibly empty).
    """
    result = await db.execute(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version_no)
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


@router.get("/{document_id}/versions/{version_id}", response_model=VersionResponse)
async def get_version(
    document_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    version_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    db: AsyncSession = Depends(get_db),
) -> DocumentVersion:
    """Fetch one version, scoped to its owning document.

    Args:
        document_id: Owning document id; a version id that exists under
            a different document is *not* returned.
        version_id: Version row id.
        db: Tenant-scoped session.

    Returns:
        The version (projected by ``response_model``).

    Raises:
        HTTPException: 404 ``Version not found`` when no version matches
            both ids in this tenant.
    """
    result = await db.execute(
        select(DocumentVersion).where(
            DocumentVersion.id == version_id,
            DocumentVersion.document_id == document_id,
        )
    )
    version = result.scalar_one_or_none()

    if not version:
        raise HTTPException(status_code=404, detail="Version not found")

    return version


async def _get_version_or_404(
    db: AsyncSession, document_id: int, version_id: int
) -> DocumentVersion:
    """Fetch one version scoped to its owning document, or raise 404.

    Args:
        db: Tenant-scoped session.
        document_id: Owning document id.
        version_id: Version row id.

    Returns:
        The matching version row.

    Raises:
        HTTPException: 404 ``Version not found`` when no version matches
            both ids in this tenant.
    """
    result = await db.execute(
        select(DocumentVersion).where(
            DocumentVersion.id == version_id,
            DocumentVersion.document_id == document_id,
        )
    )
    version = result.scalar_one_or_none()
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")
    return version


@router.post("/{document_id}/versions/{version_id}/revoke", response_model=VersionResponse)
async def revoke_version(
    document_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    version_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    db: AsyncSession = Depends(get_db),
) -> DocumentVersion:
    """Withdraw a version so it never matches retrieval again (editor).

    Status-only operator withdrawal: ``valid_to`` and the knowledge
    interval are untouched, so reactivation is lossless. Only
    ``agendada``/``vigente`` versions can be revoked; revoking an
    already-revoked version is an idempotent no-op returning it as-is.

    Args:
        document_id: Owning document id.
        version_id: Version row id.
        db: Tenant-scoped session.

    Returns:
        The version, now ``revogada`` (projected by ``response_model``).

    Raises:
        HTTPException: 404 ``Version not found``; 409 naming the states
            when the version is ``substituida`` (terminal).
    """
    version = await _get_version_or_404(db, document_id, version_id)
    try:
        return await IngestionPipeline(db).revoke_version(version)
    except InvalidVersionTransitionError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.post("/{document_id}/versions/{version_id}/reactivate", response_model=VersionResponse)
async def reactivate_version(
    document_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    version_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    db: AsyncSession = Depends(get_db),
) -> DocumentVersion:
    """Restore a revoked version to its date-derived status (editor).

    The restored status is computed from the version's validity dates
    exactly as ingestion derives it, so a version whose validity has
    since ended comes back ``substituida``, not ``vigente``.

    Args:
        document_id: Owning document id.
        version_id: Version row id.
        db: Tenant-scoped session.

    Returns:
        The version with its derived status (projected by
        ``response_model``).

    Raises:
        HTTPException: 404 ``Version not found``; 409 when the version
            is not currently ``revogada``.
    """
    version = await _get_version_or_404(db, document_id, version_id)
    try:
        return await IngestionPipeline(db).reactivate_version(version)
    except InvalidVersionTransitionError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: Annotated[int, APIPath(ge=1, le=I64_MAX)],
    db: AsyncSession = Depends(get_db),
) -> None:
    """Hard-delete a document (cascading to versions/chunks) in this tenant.

    Admin role only (RBAC registry). The delete is flushed but the
    surrounding ``get_db`` session commits on success, so a later error
    in the same request rolls it back.

    Args:
        document_id: Document to delete.
        db: Tenant-scoped session.

    Raises:
        HTTPException: 404 ``Document not found`` when absent. Returns
            204 with an empty body on success.
    """
    result = await db.execute(select(Document).where(Document.id == document_id))
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    await db.delete(document)
    await db.flush()


def _resolve_ingest_path(raw: str, data_dir: Path, tenant_id: str) -> Path:
    """Resolve and validate a client-supplied ingest path (blocking I/O).

    Both the candidate and the allowed root are fully resolved first
    (``..`` segments and symlinks collapsed), so an escape via either
    is rejected rather than string-matched. The allowed root is the
    caller's tenant ingest directory,
    ``<data_dir>/<tenant_id>/incoming``: files in another tenant's
    tree, elsewhere under ``data_dir`` (including the snapshots tree),
    or outside ``data_dir`` altogether are all rejected. Callers run
    this in a worker thread (``asyncio.to_thread``) to keep filesystem
    latency off the event loop.

    Args:
        raw: Client-provided ``file_path``.
        data_dir: Configured data directory; the tenant ingest root
            lives under it.
        tenant_id: Caller's tenant; selects the ``incoming`` tree the
            file must stay under.

    Returns:
        The resolved path, guaranteed to exist and be a regular file
        inside the tenant ingest root.

    Raises:
        HTTPException: 400 when the resolved path is outside the tenant
            ingest root, or when it does not exist / is not a file. The
            detail for the missing-file case echoes the client-supplied
            ``raw`` value only.
    """
    # Tenant must be ONE safe path segment. Normalization-equivalents
    # ("a/../victim", "./victim") resolve to a real tenant dir, so the
    # resolved-parent comparison below is what actually binds the root
    # to the claimed tenant (and rejects symlink hops to a sibling).
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-]*", tenant_id) or ".." in tenant_id:
        raise HTTPException(
            status_code=400,
            detail="file_path must be within the tenant ingest directory",
        )
    file_path = Path(raw).resolve()
    allowed_root = (data_dir / tenant_id / "incoming").resolve()
    # Depth + identity check: the root must be exactly
    # <data_dir>/<tenant>/incoming with the tenant segment intact
    # after resolution (no ".." collapse, no symlink hop).
    if allowed_root.parent.parent != data_dir.resolve() or allowed_root.parent.name != tenant_id:
        raise HTTPException(
            status_code=400,
            detail="file_path must be within the tenant ingest directory",
        )
    if not _is_within_root(file_path, allowed_root):
        raise HTTPException(
            status_code=400,
            detail=(
                "file_path must be within the tenant ingest directory "
                f"(data directory/{tenant_id}/incoming)"
            ),
        )
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=400, detail=f"File not found: {raw}")
    return file_path


def _is_within_root(file_path: Path, root: Path) -> bool:
    """Check containment after resolving both paths (no string prefixes).

    Args:
        file_path: Candidate path; need not exist.
        root: Allowed root directory.

    Returns:
        True when the resolved candidate equals ``root`` or lies under
        it. Resolution failures (``ValueError``/``OSError`` from
        ``relative_to``/``resolve``) are treated as "outside" -- fail
        closed, since the ingest root is a security boundary.
    """
    try:
        file_path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    return True

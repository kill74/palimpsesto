"""Document routes."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    DocumentCreate,
    DocumentResponse,
    VersionCreate,
    VersionResponse,
)
from palimpsesto.db.models import Document, DocumentVersion
from palimpsesto.db.session import get_db
from palimpsesto.ingest.pipeline import IngestionError, IngestionPipeline

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("", response_model=DocumentResponse)
async def create_document(
    document: DocumentCreate,
    db: AsyncSession = Depends(get_db),
) -> Document:
    """Create a new document."""
    # Check if document already exists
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
    await db.flush()
    await db.refresh(new_document)

    return new_document


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: int,
    db: AsyncSession = Depends(get_db),
) -> Document:
    """Get a document by ID."""
    result = await db.execute(select(Document).where(Document.id == document_id))
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    return document


@router.get("", response_model=list[DocumentResponse])
async def list_documents(
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
) -> list[Document]:
    """List all documents."""
    result = await db.execute(select(Document).offset(skip).limit(limit).order_by(Document.title))
    return list(result.scalars().all())


@router.post("/{document_id}/versions", response_model=VersionResponse)
async def create_version(
    document_id: int,
    version: VersionCreate,
    db: AsyncSession = Depends(get_db),
) -> DocumentVersion:
    """Add a new version to a document."""
    # Check if document exists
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

    # Ingest the file. Path validation does blocking filesystem work, so it
    # runs in a worker thread (never blocks the event loop).
    from palimpsesto.config import settings as _settings

    file_path = await asyncio.to_thread(
        _resolve_ingest_path, version.file_path, Path(_settings.data_dir)
    )

    try:
        pipeline = IngestionPipeline(db)
        new_version = await pipeline.ingest_document(
            file_path=file_path,
            title=document.title,
            valid_from=version.valid_from,
            valid_to=version.valid_to,
            source_uri=document.source_uri,
        )
        await db.refresh(new_version)
        return new_version
    except IngestionError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/{document_id}/versions", response_model=list[VersionResponse])
async def list_versions(
    document_id: int,
    db: AsyncSession = Depends(get_db),
) -> list[DocumentVersion]:
    """List all versions of a document."""
    result = await db.execute(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version_no)
    )
    return list(result.scalars().all())


@router.get("/{document_id}/versions/{version_id}", response_model=VersionResponse)
async def get_version(
    document_id: int,
    version_id: int,
    db: AsyncSession = Depends(get_db),
) -> DocumentVersion:
    """Get a specific version of a document."""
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


@router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: int,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a document and all its versions."""
    result = await db.execute(select(Document).where(Document.id == document_id))
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    await db.delete(document)
    await db.flush()


def _resolve_ingest_path(raw: str, data_dir: Path) -> Path:
    """Resolve and validate an ingest path (blocking; runs in a thread).

    Args:
        raw: Client-provided file path.
        data_dir: Allowed ingest root.

    Returns:
        The resolved, existing file path.

    Raises:
        HTTPException: 400 if outside the root or missing.
    """
    file_path = Path(raw).resolve()
    allowed_root = data_dir.resolve()
    if not _is_within_root(file_path, allowed_root):
        raise HTTPException(
            status_code=400,
            detail="file_path must be within the configured ingest data directory",
        )
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=400, detail=f"File not found: {raw}")
    return file_path


def _is_within_root(file_path: Path, root: Path) -> bool:
    """True if `file_path` resolves to `root` or inside it (no `..`/symlink escape)."""
    try:
        file_path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    return True

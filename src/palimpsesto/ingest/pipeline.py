"""Main ingestion pipeline for document versioning."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.db.models import Chunk, Document, DocumentVersion, VersionStatus
from palimpsesto.ingest.chunking import chunk_document
from palimpsesto.ingest.hash import compute_file_hash
from palimpsesto.ingest.parsing import parse_document
from palimpsesto.ingest.snapshot import Snapshot
from palimpsesto.llm.client import OllamaClient

logger = logging.getLogger(__name__)


class IngestionError(Exception):
    """Error during document ingestion."""


class VersionConflictError(IngestionError):
    """A concurrent write won the current-belief slot; the caller may retry."""


class IngestionPipeline:
    """Pipeline for ingesting document versions."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind the async session; snapshot + embedding client are created per pipeline."""
        self.session = session
        self.snapshot = Snapshot()
        self._embedding_client = OllamaClient()

    async def ingest_document(
        self,
        file_path: Path,
        title: str,
        valid_from: date,
        valid_to: date | None = None,
        source_uri: str | None = None,
        version_no: int | None = None,
    ) -> DocumentVersion:
        """Ingest a document version.

        Args:
            file_path: Path to the document file.
            title: Document title (e.g., 'Regulamento de Férias').
            valid_from: Date when this version becomes valid.
            valid_to: Date when this version stops being valid (optional).
            source_uri: URI where the document originated.
            version_no: Explicit version number; None auto-assigns next.

        Returns:
            The created DocumentVersion.

        Raises:
            IngestionError: If ingestion fails.
            VersionConflictError: If a concurrent write won the current-belief slot
                (retryable); a subclass of `IngestionError`.
        """
        try:
            # Parse the document
            logger.info(f"Parsing document: {file_path}")
            parsed_doc = parse_document(file_path)

            # Compute content hash
            content_hash = compute_file_hash(file_path)

            # Get or create document
            document = await self._get_or_create_document(title, source_uri)

            # Determine version number
            version_no = version_no or await self._get_next_version_no(document.id)

            # Check if version already exists with same hash
            existing_version = await self._find_version_by_hash(document.id, content_hash)
            if existing_version:
                logger.info(f"Version already exists: {existing_version.id}")
                return existing_version

            # Create snapshot
            logger.info(f"Creating snapshot for {title} v{version_no}")
            _, snapshot_path = self.snapshot.create_snapshot(file_path, document.id, version_no)

            # Create document version
            version = DocumentVersion(
                document_id=document.id,
                version_no=version_no,
                content_hash=content_hash,
                valid_from=valid_from,
                valid_to=valid_to,
                status=VersionStatus.AGENDADA
                if valid_from > date.today()
                else VersionStatus.VIGENTE,
                raw_path=snapshot_path,
            )
            # Close the previous belief BEFORE inserting: the current-belief
            # exclusion constraint is checked on insert (ADR 0002).
            await self._close_previous_version(version)
            self.session.add(version)
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise VersionConflictError(
                    "concurrent version change for this document; retry"
                ) from exc

            # Update status based on validity
            await self._update_version_status(version)

            # Chunk the document
            logger.info(f"Chunking document {title} v{version_no}")
            chunks = chunk_document(parsed_doc)

            # Create chunks in database
            for chunk_data in chunks:
                embedding = await self._embed_chunk(chunk_data.text)
                chunk = Chunk(
                    version_id=version.id,
                    section=chunk_data.section,
                    position=chunk_data.position,
                    page=chunk_data.page,
                    text=chunk_data.text,
                    text_source=chunk_data.text_source,
                    ocr_confidence=chunk_data.ocr_confidence,
                    ocr_engine=chunk_data.ocr_engine,
                    embedding=embedding,
                )
                self.session.add(chunk)

            await self.session.flush()
            logger.info(f"Ingested {title} v{version_no} with {len(chunks)} chunks")

            return version

        except VersionConflictError:
            # Retryable: keep the type so callers can back off and retry.
            raise
        except Exception as e:
            logger.exception(f"Ingestion failed for {file_path}")
            raise IngestionError(f"Failed to ingest document: {e}") from e

    async def _get_or_create_document(
        self,
        title: str,
        source_uri: str | None,
    ) -> Document:
        """Get existing document or create one (race-safe via a savepoint).

        Two concurrent ingests can both see "no document" and insert; the
        unique (tenant_id, title) constraint then rejects the loser. A
        SAVEPOINT lets us roll back only that insert and re-select the winner,
        instead of poisoning the whole transaction.
        """
        from sqlalchemy import select

        result = await self.session.execute(select(Document).where(Document.title == title))
        document = result.scalar_one_or_none()

        if document is None:
            try:
                async with self.session.begin_nested():
                    document = Document(title=title, source_uri=source_uri)
                    self.session.add(document)
                    await self.session.flush()
            except IntegrityError:
                # Another transaction won the insert; use its row.
                result = await self.session.execute(select(Document).where(Document.title == title))
                document = result.scalar_one_or_none()
                if document is None:
                    raise

        return document

    async def _get_next_version_no(self, document_id: int) -> int:
        """Get the next version number for a document."""
        from sqlalchemy import func, select

        result = await self.session.execute(
            select(func.max(DocumentVersion.version_no)).where(
                DocumentVersion.document_id == document_id
            )
        )
        max_version = result.scalar_one_or_none()
        return (max_version or 0) + 1

    async def _find_version_by_hash(
        self,
        document_id: int,
        content_hash: str,
    ) -> DocumentVersion | None:
        """Find a version with the same content hash."""
        from sqlalchemy import select

        result = await self.session.execute(
            select(DocumentVersion).where(
                DocumentVersion.document_id == document_id,
                DocumentVersion.content_hash == content_hash,
            )
        )
        return result.scalar_one_or_none()

    async def _update_version_status(self, version: DocumentVersion) -> None:
        """Update version status based on validity dates + close previous version.

        PALIMPSESTO §6: a version with later `valid_from` closes the previous
        version's `valid_to` to that date (unless explicitly set) + sets
        `supersedes_id`, and marks the previous version `substituida`.
        Non-schema; does not override explicit values.
        """
        today = date.today()

        if version.valid_from > today:
            version.status = VersionStatus.AGENDADA
        elif version.valid_to is not None and today >= version.valid_to:
            version.status = VersionStatus.SUBSTITUIDA
        else:
            version.status = VersionStatus.VIGENTE

        await self._close_previous_version(version)

    async def _close_previous_version(self, version: DocumentVersion) -> None:
        """Close previous belief (`known_to`), `valid_to` and `supersedes_id`."""
        from sqlalchemy import select

        try:
            result = await self.session.execute(
                select(DocumentVersion).where(
                    DocumentVersion.document_id == version.document_id,
                    DocumentVersion.id != version.id,
                    DocumentVersion.valid_from < version.valid_from,
                )
            )
            previous_versions = list(result.scalars().all())
        except Exception:  # noqa: BLE001 - never break ingestion on close
            logger.exception("Could not close previous version; continuing ingestion")
            return

        from datetime import UTC, datetime

        now = datetime.now(UTC)
        changed = False
        for previous in previous_versions:
            if previous.known_to is None:
                # knowledge close: ended when this version was learned
                previous.known_to = now
                changed = True
            if previous.valid_to is not None:
                continue  # explicitly indicated; don't override
            previous.valid_to = version.valid_from
            previous.status = VersionStatus.SUBSTITUIDA
            changed = True
            if version.supersedes_id is None and previous.id is not None:
                version.supersedes_id = previous.id
        if changed:
            # Persist the close BEFORE the new row is inserted: the
            # current-belief exclusion constraint is checked on INSERT.
            await self.session.flush()

    async def ingest_folder(
        self,
        folder_path: Path,
        title: str,
        valid_from: date,
        valid_to: date | None = None,
        source_uri: str | None = None,
    ) -> list[DocumentVersion]:
        """Ingest all supported documents from a folder.

        Args:
            folder_path: Path to folder containing documents.
            title: Document title (applied to all files).
            valid_from: Date when this version becomes valid.
            valid_to: Date when this version stops being valid.
            source_uri: URI where the documents originated.

        Returns:
            List of created DocumentVersions.

        Raises:
            IngestionError: If a document in the folder cannot be ingested.
        """
        supported_extensions = {".pdf", ".docx", ".md", ".txt"}
        versions = []

        if not folder_path.exists():
            raise IngestionError(f"Folder not found: {folder_path}")

        for file_path in folder_path.rglob("*"):
            if file_path.is_file() and file_path.suffix.lower() in supported_extensions:
                try:
                    version = await self.ingest_document(
                        file_path=file_path,
                        title=title,
                        valid_from=valid_from,
                        valid_to=valid_to,
                        source_uri=source_uri,
                    )
                    versions.append(version)
                except IngestionError as e:
                    logger.warning(f"Failed to ingest {file_path}: {e}")

        return versions

    async def _embed_chunk(self, text: str) -> list[float] | None:
        """Compute + store embedding for a chunk (graceful if backend down)."""
        try:
            vec = await self._embedding_client.embed(text)
        except Exception as e:  # noqa: BLE001 - embeddings optional
            logger.warning("Embedding unavailable for chunk, storing NULL: %s", e)
            return None
        return vec or None

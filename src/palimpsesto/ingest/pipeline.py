"""Ingestion pipeline: one source file in, one versioned, embedded DB version out.

Stage order in :meth:`IngestionPipeline.ingest_document` is load-bearing,
not incidental:

1. Parse and hash the file in worker threads (``asyncio.to_thread``) --
   both are blocking CPU/IO that must never stall the event loop (health
   checks included) on a large or scanned document. This reads the file
   twice (parse, then hash); correctness (hash-first dedup) was chosen
   over saving one read.
2. Get-or-create the ``Document`` (race-safe via savepoint), assign the
   next version number, and deduplicate by content hash -- a known hash
   returns the existing version before any snapshot or embedding work.
3. Snapshot the raw file *before* inserting the version row, under a
   hash-prefixed filename
   (``<snapshots>/<tenant>/<document_id>/v<version_no>/<hash[:12]>-<name>``)
   so the recorded ``raw_path`` never points at a file that does not exist yet.
4. Close the previous belief and flush *before* inserting the new row,
   because the current-belief exclusion constraint is checked on insert
   (ADR 0002); an insert first would be rejected on every retry.
5. Chunk (thread), embed with bounded concurrency, add chunk rows, flush.

Transaction and cleanup contract:

* The pipeline never commits. ``flush`` makes work visible inside the
  caller's transaction; the caller owns commit/rollback. On failure the
  DB side is left for the caller to roll back, while the snapshot file --
  already on disk, outside the transaction -- is handled here.
* Snapshot cleanup is snapshot-*before*-commit aware: on cancellation or
  generic failure only *this attempt's own file* is unlinked, and only
  when a post-copy stat signature (inode/mtime/size) still matches, so a
  concurrent winner that overwrote the path keeps its file. On
  ``VersionConflictError`` (a concurrent ingest won the slot) nothing is
  deleted at all: the winner's file may share the version directory, and
  an orphaned snapshot is a bounded leak, unlike deleting live data.
* Future-dated versions do not end the current belief: only their valid
  range is capped disjoint. ``known_to``/status close only when the new
  version is already effective (see ``_close_previous_version``).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date
from pathlib import Path

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.config import settings
from palimpsesto.db.models import Chunk, Document, DocumentVersion, VersionStatus
from palimpsesto.ingest.chunking import chunk_document
from palimpsesto.ingest.hash import compute_file_hash
from palimpsesto.ingest.parsing import parse_document
from palimpsesto.ingest.snapshot import Snapshot
from palimpsesto.llm.client import OllamaClient

logger = logging.getLogger(__name__)


class IngestionError(Exception):
    """Ingestion failed; the caller's DB transaction still needs rollback."""


class VersionConflictError(IngestionError):
    """A concurrent write won the current-belief slot; safe for the caller to retry.

    Kept distinct from a generic ``IngestionError`` so callers can back off
    and retry instead of failing the operation -- and so the snapshot
    cleanup path knows to keep its hands off the winner's files.
    """


class IngestionPipeline:
    """Ingest document versions into one async session (caller owns commit).

    One pipeline instance wraps one ``AsyncSession`` plus the snapshot
    store and embedding client it creates per instance. Instances are not
    shared across concurrent tasks on the same session; create one per
    unit of work.
    """

    def __init__(self, session: AsyncSession) -> None:
        """Bind ``session`` and create this pipeline's snapshot store and embedder.

        Args:
            session: Async DB session whose transaction receives all rows.
                The pipeline flushes but never commits or rolls back --
                the caller owns the transaction boundary.
        """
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
        """Ingest one file as a new (or already-known) version of a document.

        Stage order: parse -> hash -> get-or-create document -> assign
        version number -> hash deduplication -> snapshot -> close previous
        belief -> insert version -> status update -> chunk -> embed -> add
        chunks. Parsing, hashing, snapshotting and chunking run in worker
        threads; embeddings run with bounded concurrency (see
        ``_embed_chunks``). See the module docstring for the full contract.

        Args:
            file_path: Source file to parse and snapshot. Its suffix selects
                the parser; it is read twice (parse, then hash) and copied
                into the snapshot store -- never modified in place.
            title: Document title (e.g. ``'Regulamento de Férias'``). The
                document is looked up by title alone; a new title creates a
                new document. All versions of that title share it.
            valid_from: Date this version becomes valid. A future date
                creates an ``AGENDADA`` (scheduled) version that caps --
                but does not close -- the current belief.
            valid_to: Optional explicit end of validity. When an explicit
                end is already set on the *previous* version, closing
                respects it except for the disjoint-range cap described in
                ``_close_previous_version``.
            source_uri: Optional origin URI recorded only when a new
                document is created; ignored for an existing title.
            version_no: Explicit version number, or ``None`` (or any falsy
                value) to auto-assign ``max(existing) + 1``. Explicit
                numbers are not checked for collisions here -- the DB
                constraints are the backstop, surfacing as a conflict.

        Returns:
            The created ``DocumentVersion`` -- or, when the content hash is
            already known for this document, the previously ingested
            version, returned before any snapshot/chunk/embed work (but
            after parse+hash and document get-or-create, whose flush is
            part of the caller's transaction). The returned row is flushed,
            not committed: durability is the caller's commit.

        Raises:
            IngestionError: For an overlong title or a source file larger
                than ``settings.max_ingest_bytes`` (rejected before parsing,
                so no snapshot exists to discard), or wrapping any other
                failure (parse, IO, DB). For failures after the snapshot
                copy, the attempt's snapshot file is discarded first
                (stat-guarded); the caller must roll back the session
                transaction.
            VersionConflictError: If inserting the version loses the
                current-belief race (retryable subclass of
                ``IngestionError``). Deliberately discards *no* snapshot:
                a concurrent winner owns the version slot, and deleting by
                directory could remove the winner's file -- this attempt's
                uniquely named file is orphaned instead.
            asyncio.CancelledError: If the caller cancels mid-ingest; the
                attempt's own snapshot is discarded (stat-guarded, in a
                worker thread) before re-raising.
        """
        snapshot_path_str: str | None = None
        snapshot_sig: tuple[int, int, int] | None = None
        # Fail fast with a clear error: the column is String(500), and a
        # flush-time DataError would surface as an opaque ingest failure
        # (values like long SharePoint paths hit this in practice).
        if len(title) > 500:
            raise IngestionError(f"document title exceeds 500 characters ({len(title)})")
        # Reject oversize sources before parsing: parsing/hashing/snapshotting
        # a huge file would waste worker time and disk on input the caller
        # can never ingest. Stat runs in a thread like the other file IO.
        try:
            file_size = (await asyncio.to_thread(file_path.stat)).st_size
        except OSError as exc:
            raise IngestionError(f"Failed to ingest document: {exc}") from exc
        if file_size > settings.max_ingest_bytes:
            raise IngestionError(
                f"ingest file too large: {file_size} bytes exceeds limit "
                f"{settings.max_ingest_bytes}"
            )
        try:
            # Parse + hash are blocking CPU/IO work: run them in a worker
            # thread so a large/scanned document never stalls the event loop
            # (health checks included).
            logger.info(f"Parsing document: {file_path}")
            parsed_doc = await asyncio.to_thread(parse_document, file_path)

            content_hash = await asyncio.to_thread(compute_file_hash, file_path)

            document = await self._get_or_create_document(title, source_uri)

            version_no = version_no or await self._get_next_version_no(document.id)

            # Dedup before snapshot/embed: identical content is already indexed.
            existing_version = await self._find_version_by_hash(document.id, content_hash)
            if existing_version:
                logger.info(f"Version already exists: {existing_version.id}")
                return existing_version

            # Create snapshot (reuses the hash computed above: one less read).
            # The expected path is recorded BEFORE the copy so a failure or
            # cancellation during creation can still clean up its own file.
            logger.info(f"Creating snapshot for {title} v{version_no}")
            snapshot_path_str = str(
                self.snapshot.snapshot_path_for(
                    document.tenant_id,
                    document.id,
                    version_no,
                    f"{content_hash[:12]}-{file_path.name}",
                )
            )
            _, snapshot_path = await asyncio.to_thread(
                self.snapshot.create_snapshot,
                file_path,
                document.id,
                version_no,
                content_hash,
                document.tenant_id,
            )
            try:
                _st = await asyncio.to_thread(Path(snapshot_path).stat)
                snapshot_sig = (_st.st_ino, _st.st_mtime_ns, _st.st_size)
            except OSError:
                snapshot_sig = None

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

            await self._update_version_status(version)

            logger.info(f"Chunking document {title} v{version_no}")
            chunks = await asyncio.to_thread(chunk_document, parsed_doc)

            # Embeddings: bounded concurrency (one HTTP round-trip per chunk
            # sequentially took O(chunks) latency while holding the session).
            embeddings = await self._embed_chunks([c.text for c in chunks])

            for chunk_data, embedding in zip(chunks, embeddings, strict=True):
                chunk = Chunk(
                    version_id=version.id,
                    # Column is String(100): long markdown headings must not
                    # fail the whole ingest at flush time on PostgreSQL.
                    section=chunk_data.section[:100] if chunk_data.section else chunk_data.section,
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
            # Deliberately NO discard here: a conflict means another ingest
            # won this version slot, and deleting by version directory could
            # remove the winner's snapshot. Our uniquely-named file is
            # orphaned instead — a bounded leak beats data loss.
            raise
        except asyncio.CancelledError:
            await self._discard_snapshot(snapshot_path_str, snapshot_sig)
            raise
        except Exception as e:
            await self._discard_snapshot(snapshot_path_str, snapshot_sig)
            logger.exception(f"Ingestion failed for {file_path}")
            raise IngestionError(f"Failed to ingest document: {e}") from e

    async def _discard_snapshot(
        self, path_str: str | None, sig: tuple[int, int, int] | None
    ) -> None:
        """Unlink ONLY this attempt's snapshot file (never the version dir).

        The DB transaction rolls back, so nothing references the copied raw
        file. When a stat signature was captured after our copy, the file is
        removed only if it is still exactly that file (inode/mtime/size) —
        a concurrent winner that overwrote the path keeps its snapshot.
        Runs in a thread: unlinking must not block the loop, least of all
        while handling cancellation.

        Args:
            path_str: This attempt's expected snapshot path, recorded
                *before* the copy started so a failure mid-copy can still
                be cleaned up. ``None`` (cleanup before the path was even
                computed) is a no-op.
            sig: ``(inode, mtime_ns, size)`` captured by stat-ing the file
                right after this attempt's copy, or ``None`` when no proof
                of ownership exists (copy still in flight / stat failed).
                Without a signature nothing is unlinked: a bounded orphan
                leak beats deleting a concurrent winner's snapshot — the
                same principle as the version-conflict branch.

        Notes:
            Cleanup failures are logged and swallowed so they never mask
            the original ingestion error being handled by the caller.
        """
        if path_str is None:
            return

        def _unlink() -> None:
            """Unlink the snapshot file iff it is still exactly our copy."""
            if sig is None:
                return  # no proof of ownership: never unlink unguarded
            target = Path(path_str)
            try:
                st = target.stat()
            except OSError:
                return
            if (st.st_ino, st.st_mtime_ns, st.st_size) != sig:
                return
            target.unlink(missing_ok=True)

        try:
            await asyncio.to_thread(_unlink)
        except Exception:  # noqa: BLE001 - cleanup must not mask the real error
            logger.warning("Failed to discard orphan snapshot %s", path_str, exc_info=True)

    async def _embed_chunks(self, texts: list[str]) -> list[list[float] | None]:
        """Embed chunk texts with bounded concurrency (8 in flight), preserving order.

        Args:
            texts: Chunk texts in document order.

        Returns:
            One embedding (or ``None`` when the backend is unavailable for
            that chunk, see ``_embed_chunk``) per input text, in the same
            order -- ``asyncio.gather`` preserves submission order even
            though completion order varies. The cap exists because one
            sequential HTTP round-trip per chunk took O(chunks) latency
            while holding the DB session open.
        """
        semaphore = asyncio.Semaphore(8)

        async def _one(text: str) -> list[float] | None:
            """Embed one chunk text under the concurrency cap."""
            async with semaphore:
                return await self._embed_chunk(text)

        return await asyncio.gather(*[_one(t) for t in texts])

    async def _get_or_create_document(
        self,
        title: str,
        source_uri: str | None,
    ) -> Document:
        """Get the document titled ``title`` or create it, race-safely.

        Two concurrent ingests can both see "no document" and insert; the
        unique (tenant_id, title) constraint then rejects the loser. A
        SAVEPOINT lets us roll back only that insert and re-select the winner,
        instead of poisoning the whole transaction.

        Args:
            title: Lookup key -- the document is found by title alone.
            source_uri: Recorded only on creation; an existing document
                keeps its original ``source_uri``.

        Returns:
            The existing or newly created (flushed, not committed) row.

        Raises:
            IntegrityError: Re-raised when the insert loses the unique-
                constraint race but the winner's row still cannot be
                selected afterwards.

        Notes:
            If the savepoint insert loses the race but the re-select still
            finds no row, the original ``IntegrityError`` is re-raised;
            the caller's generic handler wraps it as ``IngestionError``
            (notably *not* as the retryable ``VersionConflictError``).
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
        """Return ``max(version_no) + 1`` for a document (1 when none exists yet).

        Args:
            document_id: Persisted document ID.

        Returns:
            Next candidate version number. This is a read-then-write
            sequence with no locking, so concurrent ingests can compute the
            same candidate -- the DB constraints arbitrate, surfacing as
            ``VersionConflictError`` in ``ingest_document``.
        """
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
        """Find this document's version with exactly this content hash.

        Args:
            document_id: Persisted document ID; deduplication is scoped to
                one document, so identical bytes under another title are a
                distinct version.
            content_hash: SHA-256 hex digest computed in ``ingest_document``.

        Returns:
            The existing version row, or ``None`` when this content has not
            been ingested for this document yet.
        """
        from sqlalchemy import select

        result = await self.session.execute(
            select(DocumentVersion).where(
                DocumentVersion.document_id == document_id,
                DocumentVersion.content_hash == content_hash,
            )
        )
        return result.scalar_one_or_none()

    async def _update_version_status(self, version: DocumentVersion) -> None:
        """Set this version's status from its validity dates, then close predecessors.

        Status is derived, never taken from the caller: future
        ``valid_from`` -> ``AGENDADA``; ``valid_to`` already reached ->
        ``SUBSTITUIDA`` (even for a just-created version); otherwise
        ``VIGENTE``. The constructor's initial status is thus provisional
        and this method is authoritative. It then delegates the predecessor
        closing rules (including the future-version exception) to
        :meth:`_close_previous_version` -- PALIMPSESTO §6 in its nuanced
        form: an already-effective version supersedes its predecessors,
        a future one only caps their valid ranges.

        Args:
            version: The just-inserted (flushed, so it has an ID) version
                whose status and predecessors are updated in place.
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
        """Close predecessors' belief/validity in light of ``version``, per branch.

        For every other version of the same document with an earlier
        or equal ``valid_from``:

        * Already-effective new version (``valid_from <= today``): an open
          predecessor's ``known_to`` is stamped now (the moment this version
          was learned), its unset ``valid_to`` becomes the new
          ``valid_from``, its status becomes ``SUBSTITUIDA``, and it is
          recorded as ``version.supersedes_id`` (first such predecessor
          wins; the query has no ordering).
        * Future-scheduled new version: predecessors keep their
          ``known_to`` and status -- closing belief now would make the
          still-valid version vanish from retrieval until the future date.
          Only an unset ``valid_to`` is capped to the new ``valid_from`` so
          valid ranges stay disjoint, and ``supersedes_id`` is still set.
        * Predecessor with an explicit ``valid_to``: never overridden,
          *except* that a still-open belief row whose preset end lies
          beyond the new ``valid_from`` is capped to it -- otherwise the
          partial exclusion constraint (``WHERE known_to IS NULL``) would
          reject every insert retry. Belief was captured *before* any
          mutation (``was_open``): an effective successor still closes
          belief/status and links ``supersedes_id`` on such a row, while a
          future successor only caps. A predecessor sharing the exact
          ``valid_from`` is belief/supersedes-closed like an effective one
          (a zero-length ``valid_to`` cap would violate the valid-interval
          check), so equal-dated successors never leave two current beliefs.

        Changed rows are flushed here, before the new row's insert, because
        the current-belief exclusion constraint is evaluated on insert.
        The SELECT runs in a savepoint and any failure there is logged and
        swallowed -- closing predecessors must never break ingestion itself
        (the insert constraint remains the backstop). This method is invoked
        twice per ingest: once pre-insert (with a transient, ID-less
        ``version``) and once from ``_update_version_status`` post-flush.

        Args:
            version: The new version being ingested; mutated in place
                (``supersedes_id``) and its predecessors mutated/flushed.
        """
        from sqlalchemy import select

        try:
            # SAVEPOINT: a failed SELECT must not poison the outer
            # transaction (which would fail the whole ingest at commit).
            async with self.session.begin_nested():
                result = await self.session.execute(
                    select(DocumentVersion).where(
                        DocumentVersion.document_id == version.document_id,
                        DocumentVersion.id != version.id,
                        DocumentVersion.valid_from <= version.valid_from,
                    )
                )
                previous_versions = list(result.scalars().all())
        except Exception:  # noqa: BLE001 - never break ingestion on close
            logger.exception("Could not close previous version; continuing ingestion")
            return

        from datetime import UTC, datetime

        now = datetime.now(UTC)
        # A future-scheduled version must NOT end the predecessor's current
        # belief: closing `known_to` now would make the still-valid version
        # vanish from retrieval until the future date. Only its valid range
        # is capped (ranges stay disjoint); knowledge/status close when the
        # new version is already effective.
        effective = version.valid_from <= date.today()
        changed = False
        for previous in previous_versions:
            # Capture belief BEFORE mutating it: an effective successor
            # closes known_to, and a later `known_to is None` test would
            # then wrongly skip the preset-cap/status/supersedes handling.
            was_open = previous.known_to is None
            # Equal-dated predecessors close belief like effective ones:
            # capping valid_to would be zero-length (check-constraint
            # violation), and leaving both beliefs open breaks the
            # exclusion constraint on insert.
            close_belief = was_open and (effective or previous.valid_from == version.valid_from)
            if close_belief:
                # knowledge close: ended when this version was learned
                previous.known_to = now
                changed = True
            capped_now = False
            if previous.valid_to is not None:
                if (
                    was_open
                    and previous.valid_from < version.valid_from
                    and previous.valid_to > version.valid_from
                ):
                    # Current-belief row with a preset end beyond the new
                    # version: cap it so valid ranges stay disjoint (the
                    # partial exclusion constraint WHERE known_to IS NULL
                    # would otherwise reject the insert on every retry).
                    previous.valid_to = version.valid_from
                    capped_now = True
                    changed = True
                # otherwise explicitly indicated; don't override
            elif previous.valid_from < version.valid_from:
                previous.valid_to = version.valid_from
                capped_now = True
                changed = True
            if close_belief:
                previous.status = VersionStatus.SUBSTITUIDA
                changed = True
            if (
                (close_belief or capped_now)
                and version.supersedes_id is None
                and (previous.id is not None)
            ):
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
        """Ingest every supported file under a folder, as versions of one title.

        Files are found recursively (``rglob``; traversal order is the
        filesystem's, not sorted) and each becomes a version of the *same*
        document ``title`` via :meth:`ingest_document` -- so a folder of
        distinct files produces successive versions of one document, which
        is the intended use (snapshots of one instrument over time), not a
        per-file document split. Recognised suffixes here are ``.pdf``,
        ``.docx``, ``.md`` and ``.txt`` (note: ``.text``, accepted by
        ``parse_document``, is not picked up by this folder scan).

        Args:
            folder_path: Root folder to recurse. Must exist.
            title: Document title applied to every file in the folder.
            valid_from: Validity start applied to every file.
            valid_to: Optional validity end applied to every file.
            source_uri: Optional origin recorded on document creation.

        Returns:
            Versions successfully ingested (including hash-deduplicated
            existing versions), in traversal order. Partial success is a
            normal outcome: see Raises.

        Raises:
            IngestionError: Only when ``folder_path`` does not exist.
                Per-file ``IngestionError``s (including the retryable
                ``VersionConflictError`` subclass) are caught, logged as
                warnings, and skipped -- the remaining files still ingest,
                and the caller learns of failures from the logs and the
                short result list, not from an exception. Cancellation is
                not caught and propagates.
        """
        supported_extensions = {".pdf", ".docx", ".md", ".txt"}
        versions = []

        if not folder_path.exists():
            raise IngestionError(f"Folder not found: {folder_path}")

        for file_path in folder_path.rglob("*"):
            if file_path.is_file() and file_path.suffix.lower() in supported_extensions:
                try:
                    # Per-file SAVEPOINT: a failed flush leaves the session
                    # needing rollback; without it every later file fails on
                    # the poisoned session and the caller's commit would
                    # roll back the files that actually succeeded.
                    async with self.session.begin_nested():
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
        """Embed one chunk, degrading to ``None`` (NULL) when the backend is down.

        Args:
            text: Chunk text to embed via this pipeline's embedding client.

        Returns:
            The embedding vector, or ``None`` when the backend raises or
            returns an empty/falsy vector. Embeddings are deliberately
            optional: a chunk with a NULL embedding stays stored and
            searchable by text, whereas failing the whole ingest because
            the embedder is unreachable would lose the version entirely.
        """
        try:
            vec = await self._embedding_client.embed(text)
        except Exception as e:  # noqa: BLE001 - embeddings optional
            logger.warning("Embedding unavailable for chunk, storing NULL: %s", e)
            return None
        if not vec:
            return None
        if len(vec) != settings.embedding_dim:
            # Wrong-dimension vectors would explode the flush against
            # Vector(embedding_dim) with an opaque DB error; degrade to
            # NULL like any other embedding failure instead.
            logger.warning(
                "Embedding dimension mismatch (got %s, expected %s); storing NULL",
                len(vec),
                settings.embedding_dim,
            )
            return None
        return vec

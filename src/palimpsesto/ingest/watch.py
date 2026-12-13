"""Poll a folder and ingest documents once they have stopped changing.

Stability rationale: files dropped into a watched folder are often still
being written (copy in flight, editor saving, download finishing). Ingesting
on first sight would index a partial document whose later completion never
looks like a new file. A file is therefore ingested only after its
``(size, mtime_ns)`` signature is seen unchanged on two consecutive polls:
a writer appending between polls changes the signature and resets the
stability counter, so only a settled file reaches the pipeline.

Retry and disappearance semantics:

* A failed ingest is logged, recorded in the result's ``failed`` list, and
  the pending entry is kept (with its stability count already >= 2), so the
  next poll retries the same signature without waiting for another change.
* A successful ingest records the signature as ingested; later polls skip
  the unchanged file, while a size/mtime change makes it pending again.
* A file that vanishes drops its pending entry (there is nothing stable to
  ingest), but its ingested signature is kept: if the identical file
  reappears it is recognised as already ingested instead of being ingested
  twice.
* Unreadable files (``stat`` failing) are skipped with a warning rather
  than aborting the whole scan.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from palimpsesto.ingest.pipeline import IngestionPipeline

logger = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = {".pdf", ".docx", ".md", ".txt", ".text", ".html", ".htm"}


@dataclass(frozen=True)
class FileSignature:
    """Identity of a file's state for stability and change detection.

    ``size`` is the file length in bytes and ``mtime_ns`` its modification
    time in nanoseconds, both from ``Path.stat()``. Two polls reporting the
    same signature mean the file did not change between them.
    """

    size: int
    mtime_ns: int


def _scan_folder(root: Path) -> dict[Path, FileSignature]:
    """Collect signatures for every supported file under ``root``.

    Recurses with ``rglob("*")`` in sorted path order, follows symlinks
    (``is_file()``), keeps only :data:`SUPPORTED_SUFFIXES`, and stat()s each
    surviving file. A file whose ``stat()`` raises ``OSError`` (deleted or
    made unreadable mid-scan) is skipped with a warning instead of aborting
    the scan.

    Args:
        root: Folder to scan recursively.

    Returns:
        Mapping of file path to its ``(size, mtime_ns)`` signature, in
        sorted path order.
    """
    signatures: dict[Path, FileSignature] = {}
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        try:
            stat_result = path.stat()
        except OSError:
            logger.warning("Skipping unreadable file in watch folder: %s", path, exc_info=True)
            continue
        if not path.is_file():
            continue
        signatures[path] = FileSignature(size=stat_result.st_size, mtime_ns=stat_result.st_mtime_ns)
    return signatures


async def watch_folder(
    session_factory: Callable[[], AbstractAsyncContextManager[Any]],
    folder: Path,
    title: str,
    valid_from: date,
    valid_to: date | None = None,
    *,
    poll_interval: float = 5.0,
    max_polls: int | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> dict[str, Any]:
    """Watch ``folder`` and ingest each settled supported file as a new version.

    Polls the folder until ``max_polls`` polls have run (forever when
    ``max_polls`` is ``None``), sleeping ``poll_interval`` seconds between
    polls but never after the final poll. A file is ingested through
    :class:`IngestionPipeline` (in a fresh session from ``session_factory``
    per attempt, with ``source_uri`` ``watch://<path>``) only after its
    signature is unchanged across two consecutive polls; unchanged
    already-ingested files are skipped, and a changed file becomes pending
    again. See the module docstring for the stability, retry, and
    disappearance semantics.

    Args:
        session_factory: Zero-argument factory returning an async context
            manager that yields the session for one ingest attempt.
        folder: Folder to watch recursively. Must exist and be a directory.
        title: Document title applied to every ingested file.
        valid_from: Validity start applied to every ingested file.
        valid_to: Optional validity end applied to every ingested file.
        poll_interval: Seconds to sleep between polls.
        max_polls: Maximum number of polls, or ``None`` to poll forever.
        sleep: Awaitable sleep callable (injectable for tests).

    Returns:
        Summary dict with ``polls`` (polls executed), ``ingested`` and
        ``failed`` (string paths, one entry per ingest attempt in attempt
        order -- a file ingested, then modified and re-ingested, appears
        twice), ``folder``, and ``title``.

    Raises:
        ValueError: When ``folder`` does not exist or is not a directory.
    """
    if not folder.is_dir():
        raise ValueError(f"Watch folder not found: {folder}")

    ingested_signatures: dict[Path, FileSignature] = {}
    pending: dict[Path, tuple[FileSignature, int]] = {}
    ingested: list[str] = []
    failed: list[str] = []
    polls = 0

    while max_polls is None or polls < max_polls:
        polls += 1
        current = _scan_folder(folder)
        # Vanished files lose their pending entry; the ingested signature is
        # deliberately kept so an identical reappearance is skipped.
        for vanished in set(pending) - set(current):
            del pending[vanished]
        for path in sorted(current):
            sig = current[path]
            if ingested_signatures.get(path) == sig:
                continue
            pending_entry = pending.get(path)
            if pending_entry is not None and pending_entry[0] == sig:
                seen = pending_entry[1] + 1
            else:
                seen = 1
            pending[path] = (sig, seen)
            if seen < 2:
                continue
            try:
                async with session_factory() as session:
                    pipeline = IngestionPipeline(session)
                    await pipeline.ingest_document(
                        file_path=path,
                        title=title,
                        valid_from=valid_from,
                        valid_to=valid_to,
                        source_uri=f"watch://{path}",
                    )
            except Exception:
                logger.exception("Failed to ingest watched file: %s", path)
                failed.append(str(path))
            else:
                ingested_signatures[path] = sig
                del pending[path]
                ingested.append(str(path))
        if max_polls is None or polls < max_polls:
            await sleep(poll_interval)

    return {
        "polls": polls,
        "ingested": ingested,
        "failed": failed,
        "folder": str(folder),
        "title": title,
    }

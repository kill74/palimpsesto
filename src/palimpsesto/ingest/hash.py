"""Content hashing for document versioning and deduplication.

SHA-256 hex digests are the content identity used across ingestion: the
pipeline deduplicates a version by hash, and snapshot filenames embed a
hash prefix so concurrent ingests of distinct content never share a path.
Hashing is therefore a correctness primitive, not a checksum convenience --
two different byte strings must not collide in practice, and the same bytes
must always produce the same digest.

Failure mode: file hashing performs real blocking IO and does not catch
``OSError``; async callers offload it (the pipeline uses ``asyncio.to_thread``)
so large files cannot stall the event loop.
"""

from __future__ import annotations

import hashlib
from pathlib import Path


def compute_file_hash(file_path: Path) -> str:
    """Compute the SHA-256 hash of a file's bytes, streaming in blocks.

    Args:
        file_path: Path to the file to hash. Must exist and be readable;
            no existence check is done here, by design, so the caller owns
            that failure mode.

    Returns:
        Lowercase hex digest (64 characters) of the exact file bytes.

    Notes:
        ``OSError`` (e.g. ``FileNotFoundError``, ``PermissionError``) from
        opening or reading the file propagates unwrapped; this function
        deliberately adds no handling layer of its own. This is blocking
        IO -- async callers should use ``asyncio.to_thread``. The file is
        read in 8192-byte blocks so memory stays bounded regardless of file
        size: hashing a large upload must not load it whole into RAM.
    """
    sha256 = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def compute_text_hash(text: str) -> str:
    """Compute the SHA-256 hash of text encoded as UTF-8.

    Args:
        text: Text to hash. Encoding is fixed to UTF-8 (not locale or
            platform dependent) so digests are reproducible across machines.

    Returns:
        Lowercase hex digest (64 characters) of ``text.encode("utf-8")``.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_bytes_hash(data: bytes) -> str:
    """Compute the SHA-256 hash of raw bytes without any text encoding.

    Args:
        data: Bytes to hash exactly as given (no newline or encoding
            normalisation is applied, so this matches ``compute_file_hash``
            for an equivalent in-memory payload).

    Returns:
        Lowercase hex digest (64 characters) of ``data``.
    """
    return hashlib.sha256(data).hexdigest()

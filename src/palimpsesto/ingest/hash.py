"""Content hashing for document versioning."""

from __future__ import annotations

import hashlib
from pathlib import Path


def compute_file_hash(file_path: Path) -> str:
    """Compute SHA-256 hash of a file.

    Args:
        file_path: Path to the file to hash.

    Returns:
        Hex digest of the file content.
    """
    sha256 = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def compute_text_hash(text: str) -> str:
    """Compute SHA-256 hash of text content.

    Args:
        text: Text content to hash.

    Returns:
        Hex digest of the text content.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_bytes_hash(data: bytes) -> str:
    """Compute SHA-256 hash of bytes data.

    Args:
        data: Bytes data to hash.

    Returns:
        Hex digest of the data.
    """
    return hashlib.sha256(data).hexdigest()

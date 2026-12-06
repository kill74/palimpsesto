"""Manifest schema + validator (DA0).

The manifest stores provenance only — never fetched content. Every entry must
carry source, url, revision id, retrieval timestamp, licence, attribution,
SHA-256 of the raw bytes, language variant and PII-scan result.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

REQUIRED_FIELDS = (
    "source",
    "url",
    "revision_id",
    "retrieved_at",
    "licence",
    "attribution",
    "sha256",
    "language_variant",
    "pii_scan",
)
ALLOWED_VARIANTS = ("pt-pt", "pt-pt-mixed-unverified")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class ManifestError(ValueError):
    """Raised when a manifest or entry fails validation."""


def validate_entry(entry: dict[str, Any]) -> None:
    """Validate one manifest entry; raise `ManifestError` on the first problem.

    Args:
        entry: A mapping with the provenance fields for one fetched artifact.

    Raises:
        ManifestError: If a required field is missing or malformed.
    """
    if not isinstance(entry, dict):
        raise ManifestError("entry must be a mapping")
    for field in REQUIRED_FIELDS:
        if field not in entry or entry[field] in (None, ""):
            raise ManifestError(f"missing required field: {field}")
    if not _SHA256.match(str(entry["sha256"])):
        raise ManifestError("sha256 must be a 64-character hex digest")
    variant = str(entry["language_variant"]).lower()
    if variant not in ALLOWED_VARIANTS:
        raise ManifestError(f"language_variant must be one of {ALLOWED_VARIANTS}, got {variant!r}")
    try:
        datetime.fromisoformat(str(entry["retrieved_at"]))
    except ValueError as exc:
        raise ManifestError("retrieved_at must be an ISO-8601 timestamp") from exc
    pii = entry["pii_scan"]
    if not isinstance(pii, dict) or "clean" not in pii or "flags" not in pii:
        raise ManifestError("pii_scan must contain `clean` and `flags`")
    if pii["clean"] is not True:
        raise ManifestError("an entry with PII flags must be excluded, not ingested")


def validate_manifest(manifest: dict[str, Any]) -> None:
    """Validate a whole manifest document.

    Args:
        manifest: Mapping with `version` and a non-empty `entries` list.

    Raises:
        ManifestError: If the structure is invalid or any entry fails.
    """
    if manifest.get("version") != 1:
        raise ManifestError("manifest.version must be 1")
    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ManifestError("manifest.entries must be a non-empty list")
    for i, entry in enumerate(entries):
        try:
            validate_entry(entry)
        except ManifestError as exc:
            raise ManifestError(f"entries[{i}]: {exc}") from exc

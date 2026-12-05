"""Common fetcher interface for versioned PT-PT sources (DA1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class DocumentVersion:
    """One real version of a document, with provenance."""

    doc_id: str
    title: str
    revision_id: str
    valid_from: date
    text: str
    source_url: str
    licence: str
    attribution: str
    language_variant: str = "pt-pt"
    edit_summary: str = ""


class Fetcher(Protocol):
    """A fetcher exposes candidates, versions and normalization."""

    def list_candidates(self) -> list[dict[str, object]]:
        """List candidate documents without fetching full texts."""
        ...

    def fetch_versions(self, candidate: dict[str, object]) -> list[DocumentVersion]:
        """Fetch the version history of one candidate."""
        ...

    def normalize(self, version: DocumentVersion, output_dir: Path) -> Path:
        """Write a normalized markdown file for ingestion; return its path."""
        ...

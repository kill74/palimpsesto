"""Public ingestion facade: parsing, chunking, hashing, snapshots, pipeline.

This package turns a source file into a persisted ``DocumentVersion`` with
embedded chunks. The re-exported names are the stable entry points most
callers need; deeper helpers (OCR engine bounds, SharePoint delta sync) stay
in their submodules (``palimpsesto.ingest.ocr``,
``palimpsesto.ingest.sharepoint_sync``) and are imported directly, so this
facade does not imply they share the same import-time cost or optional
dependencies.
"""

from palimpsesto.ingest.chunking import Chunk, chunk_document
from palimpsesto.ingest.hash import compute_file_hash, compute_text_hash
from palimpsesto.ingest.parsing import ParsedDocument, Section, parse_document
from palimpsesto.ingest.pipeline import IngestionError, IngestionPipeline
from palimpsesto.ingest.snapshot import Snapshot, SnapshotError

__all__ = [
    "Chunk",
    "IngestionError",
    "IngestionPipeline",
    "ParsedDocument",
    "Section",
    "Snapshot",
    "SnapshotError",
    "chunk_document",
    "compute_file_hash",
    "compute_text_hash",
    "parse_document",
]

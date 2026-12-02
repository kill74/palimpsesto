"""Ingestion package."""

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

"""Chunk text provenance (native vs OCR) + OCR confidence/engine.

Additive columns on `chunks`; `chunks` already has tenant RLS, so the new
columns inherit the same tenant isolation. Backfill is the server default
`native` (no data rewrite).

Revision ID: 009_chunk_provenance
Revises: 008_sync_state
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "009_chunk_provenance"
down_revision: str | None = "008_sync_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add provenance columns with a safe `native` backfill."""
    op.add_column(
        "chunks",
        sa.Column("text_source", sa.String(length=16), nullable=False, server_default="native"),
    )
    op.add_column("chunks", sa.Column("ocr_confidence", sa.Float(), nullable=True))
    op.add_column("chunks", sa.Column("ocr_engine", sa.String(length=64), nullable=True))
    op.create_check_constraint(
        "ck_chunks_text_source", "chunks", "text_source IN ('native', 'ocr')"
    )
    op.create_check_constraint(
        "ck_chunks_ocr_confidence",
        "chunks",
        "ocr_confidence IS NULL OR (ocr_confidence >= 0 AND ocr_confidence <= 1)",
    )


def downgrade() -> None:
    """Remove the provenance columns (no data loss for core chunk text)."""
    op.drop_constraint("ck_chunks_ocr_confidence", "chunks", type_="check")
    op.drop_constraint("ck_chunks_text_source", "chunks", type_="check")
    op.drop_column("chunks", "ocr_engine")
    op.drop_column("chunks", "ocr_confidence")
    op.drop_column("chunks", "text_source")

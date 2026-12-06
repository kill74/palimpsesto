"""Align timestamp columns with the ORM: SET NOT NULL (backfilled).

The initial migration created `created_at`/`updated_at`/`ingested_at` without
`NOT NULL`, while the SQLAlchemy models declare them non-nullable. This
backfills any NULLs and enforces `NOT NULL` so ORM assumptions hold.

Revision ID: 005_timestamps_not_null
Revises: 004_rls
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "005_timestamps_not_null"
down_revision: str | None = "004_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS: tuple[tuple[str, str], ...] = (
    ("documents", "created_at"),
    ("documents", "updated_at"),
    ("document_versions", "ingested_at"),
    ("contradictions", "created_at"),
    ("contradictions", "updated_at"),
    ("eval_runs", "created_at"),
)


def upgrade() -> None:
    """Backfill NULL timestamps then enforce NOT NULL."""
    for table, column in _COLUMNS:
        op.execute(
            sa.text(f"UPDATE {table} SET {column} = now() WHERE {column} IS NULL")
        )
        op.alter_column(table, column, existing_type=sa.DateTime(timezone=True), nullable=False)


def downgrade() -> None:
    """Relax the columns back to nullable."""
    for table, column in _COLUMNS:
        op.alter_column(table, column, existing_type=sa.DateTime(timezone=True), nullable=True)

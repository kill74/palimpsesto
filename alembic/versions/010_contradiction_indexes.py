"""Indexes for contradiction lookups (ask warnings, list, FK cascades).

`contradictions` was the only tenant table without secondary indexes beyond
`tenant_id` (migration 003), so every `/ask` and contradiction-list call
sequentially scanned the whole table. Additive only.

Revision ID: 010_contradiction_indexes
Revises: 009_chunk_provenance
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "010_contradiction_indexes"
down_revision: str | None = "009_chunk_provenance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add chunk/status and tenant/status/created lookup indexes."""
    op.create_index("ix_contradictions_chunk_a_status", "contradictions", ["chunk_a_id", "status"])
    op.create_index("ix_contradictions_chunk_b_status", "contradictions", ["chunk_b_id", "status"])
    op.create_index(
        "ix_contradictions_tenant_status_created",
        "contradictions",
        ["tenant_id", "status", "created_at"],
    )


def downgrade() -> None:
    """Drop the contradiction lookup indexes."""
    op.drop_index("ix_contradictions_tenant_status_created", table_name="contradictions")
    op.drop_index("ix_contradictions_chunk_b_status", table_name="contradictions")
    op.drop_index("ix_contradictions_chunk_a_status", table_name="contradictions")

"""Bitemporal knowledge time: known_from/known_to + current-belief exclusion.

See docs/adr/0002-bitemporal-known-time.md.

Lock behavior on a populated table: `ADD COLUMN` with a constant default and
`UPDATE` backfills take ACCESS EXCLUSIVE briefly; this is a single-row-per-version
update and the table is small in practice. The exclusion constraint is added
after the backfill so only one current-belief row per document remains.

Revision ID: 006_known_time
Revises: 005_timestamps_not_null
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "006_known_time"
down_revision: str | None = "005_timestamps_not_null"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add knowledge-time columns, backfill, and guard current-belief overlap."""
    # Provided like pgvector in docker-init.sql; IF NOT EXISTS is a no-op when present.
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.add_column(
        "document_versions",
        sa.Column(
            "known_from",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "document_versions", sa.Column("known_to", sa.DateTime(timezone=True), nullable=True)
    )
    # Backfill: knowledge began when the version was ingested.
    op.execute("UPDATE document_versions SET known_from = COALESCE(ingested_at, now())")
    # Every non-latest version stopped being current belief when its successor
    # was learned (successor known_from = its ingested_at).
    op.execute(
        """
        UPDATE document_versions dv
        SET known_to = sub.next_from
        FROM (
            SELECT v.id, MIN(v2.known_from) AS next_from
            FROM document_versions v
            JOIN document_versions v2
              ON v2.document_id = v.document_id AND v2.version_no > v.version_no
            GROUP BY v.id
        ) sub
        WHERE dv.id = sub.id
        """
    )
    op.create_check_constraint(
        "ck_dv_known_interval", "document_versions", "known_to IS NULL OR known_to > known_from"
    )
    op.create_check_constraint(
        "ck_dv_valid_interval", "document_versions", "valid_to IS NULL OR valid_to > valid_from"
    )
    # Current belief only: a document cannot believe two overlapping valid
    # intervals at once. Explicitly valid_to-ranged rows may coexist.
    op.execute(
        """
        ALTER TABLE document_versions
        ADD CONSTRAINT excl_dv_current_valid_overlap
        EXCLUDE USING gist (
            tenant_id WITH =,
            document_id WITH =,
            daterange(valid_from, valid_to, '[)') WITH &&
        ) WHERE (known_to IS NULL)
        """
    )
    op.create_index(
        "idx_dv_document_valid_known",
        "document_versions",
        ["document_id", "valid_from", "known_from"],
    )


def downgrade() -> None:
    """Drop the knowledge-time layer (app falls back to known_as_of=now)."""
    op.drop_index("idx_dv_document_valid_known", table_name="document_versions")
    op.execute(
        "ALTER TABLE document_versions DROP CONSTRAINT IF EXISTS excl_dv_current_valid_overlap"
    )
    op.drop_constraint("ck_dv_valid_interval", "document_versions", type_="check")
    op.drop_constraint("ck_dv_known_interval", "document_versions", type_="check")
    op.drop_column("document_versions", "known_to")
    op.drop_column("document_versions", "known_from")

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
    # was learned (successor known_from = its ingested_at). Clamp: bulk
    # imports share one transaction timestamp (PG now() is constant per
    # transaction), so next_from can equal -- or predate -- known_from;
    # writing it verbatim violated ck_dv_known_interval and wedged the
    # upgrade at 005 on populated databases.
    op.execute(
        """
        UPDATE document_versions dv
        SET known_to = CASE
            WHEN sub.next_from > dv.known_from THEN sub.next_from
            ELSE dv.known_from + interval '1 microsecond'
        END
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
    # NOTE: no ck_dv_valid_interval here -- migration 001 already created
    # the identical ck_valid_to_after_valid_from; the duplicate (added
    # by an earlier revision of this file) is dropped by migration 012.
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
    op.drop_constraint("ck_dv_known_interval", "document_versions", type_="check")
    # Drop the historical duplicate too if this database got it from an
    # earlier revision of this migration.
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT IF EXISTS ck_dv_valid_interval")
    op.drop_column("document_versions", "known_to")
    op.drop_column("document_versions", "known_from")

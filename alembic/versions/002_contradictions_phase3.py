"""Phase 3 contradictions: additive nullable columns on `contradictions`.

Revision ID: 002_contradictions_phase3
Revises: 001_initial
Create Date: 2024-01-02 00:00:00.000000

NO column removed; NOTHING dropped. Adds nli_status, mode, nli_score_ab,
nli_score_ba, as_of, signals. User-approved schema change.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "002_contradictions_phase3"
down_revision: str | None = "001_initial"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("contradictions", sa.Column("nli_status", sa.String(20), nullable=True))
    op.add_column("contradictions", sa.Column("mode", sa.String(20), nullable=True))
    op.add_column("contradictions", sa.Column("nli_score_ab", sa.Float, nullable=True))
    op.add_column("contradictions", sa.Column("nli_score_ba", sa.Float, nullable=True))
    op.add_column("contradictions", sa.Column("as_of", sa.Date, nullable=True))
    op.add_column("contradictions", sa.Column("signals", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("contradictions", "signals")
    op.drop_column("contradictions", "as_of")
    op.drop_column("contradictions", "nli_score_ba")
    op.drop_column("contradictions", "nli_score_ab")
    op.drop_column("contradictions", "mode")
    op.drop_column("contradictions", "nli_status")

"""Tenant+knowledge index for the retrieval belief CTE.

Every retrieval ranking query now filters `document_versions` by tenant
and knowledge interval inside SQL (`BELIEF_CTE` in
`palimpsesto/retrieval/temporal.py`), so `(tenant_id, known_from)` is the
leading lookup. Additive only.

Revision ID: 011_tenant_known_index
Revises: 010_contradiction_indexes
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "011_tenant_known_index"
down_revision: str | None = "010_contradiction_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the tenant/known_from lookup index on document_versions."""
    op.create_index("idx_dv_tenant_known_from", "document_versions", ["tenant_id", "known_from"])


def downgrade() -> None:
    """Drop the tenant/known_from lookup index."""
    op.drop_index("idx_dv_tenant_known_from", table_name="document_versions")

"""SharePoint sync state (delta token + idempotency keys), RLS-scoped.

Revision ID: 008_sync_state
Revises: 007_audit_log
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "008_sync_state"
down_revision: str | None = "007_audit_log"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the tenant-scoped sync-state table with RLS."""
    op.create_table(
        "sharepoint_sync_state",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("drive_id", sa.String(length=200), nullable=False),
        sa.Column("delta_token", sa.Text(), nullable=True),
        sa.Column(
            "item_keys", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("tenant_id", "drive_id", name="uq_sync_state_tenant_drive"),
    )
    op.create_index("idx_sync_state_tenant", "sharepoint_sync_state", ["tenant_id"])
    op.execute("ALTER TABLE sharepoint_sync_state ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE sharepoint_sync_state FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON sharepoint_sync_state
        USING (
            tenant_id::text = NULLIF(current_setting('app.tenant_id', true), '')
            OR (
                EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rls_bypass')
                AND pg_has_role(current_user, 'rls_bypass', 'MEMBER')
            )
        )
        """
    )


def downgrade() -> None:
    """Drop the sync-state table."""
    op.drop_index("idx_sync_state_tenant", table_name="sharepoint_sync_state")
    op.drop_table("sharepoint_sync_state")

"""Data-lifecycle audit log: append-only, RLS-scoped, no content/secrets.

Append-only is enforced by a trigger (works even for the owner) and by
revoking UPDATE/DELETE/TRUNCATE from the `app` role. No document content or
secrets are stored: only who/what/when/scope/counts/request id.

Revision ID: 007_audit_log
Revises: 006_known_time
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "007_audit_log"
down_revision: str | None = "006_known_time"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the audit table with RLS and append-only protection."""
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("actor", sa.String(length=200), nullable=False),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("scope", sa.String(length=200), nullable=True),
        sa.Column("counts", postgresql.JSONB(), nullable=True),
        sa.Column("request_id", sa.String(length=100), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("idx_audit_log_tenant_created", "audit_log", ["tenant_id", "created_at"])
    op.execute("ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_log FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON audit_log
        USING (
            tenant_id::text = NULLIF(current_setting('app.tenant_id', true), '')
            OR (
                EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rls_bypass')
                AND pg_has_role(current_user, 'rls_bypass', 'MEMBER')
            )
        )
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only (no UPDATE/DELETE)';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_log_no_modify BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()
        """
    )
    # The app role may append and read, never mutate or truncate.
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app') THEN
                EXECUTE 'REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM app';
            END IF;
        END $$
        """
    )


def downgrade() -> None:
    """Drop the audit table and its trigger function."""
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_modify ON audit_log")
    op.execute("DROP FUNCTION IF EXISTS audit_log_append_only()")
    op.drop_index("idx_audit_log_tenant_created", table_name="audit_log")
    op.drop_table("audit_log")

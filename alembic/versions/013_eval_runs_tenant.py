"""Tenant-scope ``eval_runs`` (benchmark runs become per-tenant).

Revision ID: 013_eval_runs_tenant
Revises: 012_tenant_fk_privileges
Create Date: 2026-12-13 00:00:00.000000

``eval_runs`` was deliberately global (migration 003 left it without a
``tenant_id``). It now carries ``tenant_id`` like every other product
table, so the session tenant listener scopes it, the PostgreSQL
``tenant_isolation`` RLS policy (same expression as migration 004)
covers it, and data-lifecycle export/erasure discovery includes it.
Existing rows are backfilled to ``'default'`` — the tenant every
unscoped benchmark/CLI insert already ran under.

SQLite (test-only) path: column + backfill + index only (no RLS).

downgrade() drops the policy, disables RLS, drops the index and the
column (the tenant assignment is lost — expected for a rollback).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "013_eval_runs_tenant"
down_revision: str | None = "012_tenant_fk_privileges"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _upgrade_pg() -> None:
    op.add_column("eval_runs", sa.Column("tenant_id", sa.String(64), nullable=True))
    op.execute("UPDATE eval_runs SET tenant_id = 'default' WHERE tenant_id IS NULL")
    op.alter_column(
        "eval_runs",
        "tenant_id",
        existing_type=sa.String(64),
        nullable=False,
        server_default="default",
    )
    op.execute("ALTER TABLE eval_runs ENABLE ROW LEVEL SECURITY")
    # The app connects as the table owner; without FORCE the policy
    # would silently never apply to it.
    op.execute("ALTER TABLE eval_runs FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON eval_runs
        USING (
            -- FAIL-CLOSED: unset or empty tenant GUC -> no rows
            tenant_id::text = NULLIF(current_setting('app.tenant_id', true), '')
            -- explicit, restricted, auditable bypass for migrations/admin:
            -- membership of the `rls_bypass` role (cannot be self-granted);
            -- EXISTS guards against the role not being provisioned
            OR (
                EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rls_bypass')
                AND pg_has_role(current_user, 'rls_bypass', 'MEMBER')
            )
        )
        """
    )
    op.create_index("idx_eval_runs_tenant_created_at", "eval_runs", ["tenant_id", "created_at"])


def _upgrade_sqlite() -> None:
    """SQLite: column + backfill + index (no RLS; batch-alter for NOT NULL)."""
    op.add_column("eval_runs", sa.Column("tenant_id", sa.String(64), nullable=True))
    op.execute("UPDATE eval_runs SET tenant_id = 'default' WHERE tenant_id IS NULL")
    with op.batch_alter_table("eval_runs") as batch_op:
        batch_op.alter_column(
            "tenant_id",
            existing_type=sa.String(64),
            nullable=False,
            server_default="default",
        )
    op.create_index("idx_eval_runs_tenant_created_at", "eval_runs", ["tenant_id", "created_at"])


def upgrade() -> None:
    """Add ``tenant_id`` to ``eval_runs`` with RLS tenant isolation."""
    if op.get_bind().dialect.name == "postgresql":
        _upgrade_pg()
    else:
        _upgrade_sqlite()


def _downgrade_pg() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON eval_runs")
    op.execute("ALTER TABLE eval_runs NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE eval_runs DISABLE ROW LEVEL SECURITY")
    op.drop_index("idx_eval_runs_tenant_created_at", table_name="eval_runs")
    op.drop_column("eval_runs", "tenant_id")


def _downgrade_sqlite() -> None:
    """SQLite: drop the index and column (batch-alter recreates the table)."""
    op.drop_index("idx_eval_runs_tenant_created_at", table_name="eval_runs")
    with op.batch_alter_table("eval_runs") as batch_op:
        batch_op.drop_column("tenant_id")


def downgrade() -> None:
    """Reverse the ``eval_runs`` tenant scoping (tenant assignment lost)."""
    if op.get_bind().dialect.name == "postgresql":
        _downgrade_pg()
    else:
        _downgrade_sqlite()

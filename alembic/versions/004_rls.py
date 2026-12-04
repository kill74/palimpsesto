"""WP1: row-level security — database-level tenant isolation (layer 3).

Revision ID: 004_rls
Revises: 003_tenant_id
Create Date: 2026-12-04 00:00:00.000000

Enables ``ROW LEVEL SECURITY`` with ``FORCE`` on the four tenant-scoped
tables so the policy binds the table owner too (the application role),
using one permissive policy per table::

    tenant_id::text = NULLIF(current_setting('app.tenant_id', true), '')
    OR (pg_has_role(current_user, 'rls_bypass', 'MEMBER'))  -- + EXISTS guard

- FAIL-CLOSED: GUC unset or empty -> ``tenant_id = NULL`` -> NO rows.
  The application always binds ``app.tenant_id`` per transaction in
  ``Database.session()``; raw connections and the `migrator` must not
  rely on the old no-op — see bypass below. (SQLite has no RLS; app
  layers 1+2 still apply there.)
- GUC set by ``Database.session()`` via transaction-scoped
  ``set_config(..., true)``: only the session's tenant rows are visible,
  including to raw ``text()`` SQL that might forget the explicit tenant
  clause (the two app-level layers still apply on top).
- BYPASS, explicit + audited: membership of the ``rls_bypass`` role
  (provisioned outside this migration; ``migrator`` is a member; the app
  role is NOT; membership cannot be self-granted). ``WITH CHECK`` lets a
  bypassed session insert any tenant.

Measured against pgvector 0.8.7 ivfflat with 50k chunks / 2 tenants: the
tenant predicate rides the existing index scan as a post-scan filter (see
docs/hardening/REPORT.md for the EXPLAIN outputs).

downgrade() drops the policies and disables RLS; no data is touched.
"""

from __future__ import annotations

from alembic import op

revision: str = "004_rls"
down_revision: str | None = "003_tenant_id"
branch_labels: str | None = None
depends_on: str | None = None

TENANT_TABLES = ("documents", "document_versions", "chunks", "contradictions")


def upgrade() -> None:
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # The app connects as the table owner; without FORCE the policy
        # would silently never apply to it.
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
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


def downgrade() -> None:
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

"""WP1: row-level security — database-level tenant isolation (layer 3).

Revision ID: 004_rls
Revises: 003_tenant_id
Create Date: 2026-12-04 00:00:00.000000

Enables ``ROW LEVEL SECURITY`` with ``FORCE`` on the four tenant-scoped
tables so the policy binds the table owner too (the application role),
using one permissive policy per table::

    current_setting('app.tenant_id', true) IS NULL
    OR tenant_id = current_setting('app.tenant_id', true)

- GUC unset OR empty (alembic, ad-hoc psql, hermetic SQLite tests, or a
  pooled connection whose LOCAL value reverted): NULLIF(..., '') IS NULL
  makes the policy a no-op and every row visible — behaviour is unchanged
  for callers that predate tenant isolation.
- GUC set by ``Database.session()`` via transaction-scoped
  ``set_config(..., true)``: only the session's tenant rows are visible,
  including to raw ``text()`` SQL that might forget the explicit tenant
  clause (the two app-level layers still apply on top).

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
                NULLIF(current_setting('app.tenant_id', true), '') IS NULL
                OR tenant_id = current_setting('app.tenant_id', true)
            )
            """
        )


def downgrade() -> None:
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

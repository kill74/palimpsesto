"""WP1: tenant isolation — add `tenant_id` to tenant-scoped tables.

Revision ID: 003_tenant_id
Revises: 002_contradictions_phase3
Create Date: 2026-12-04 00:00:00.000000

- `tenant_id` NOT NULL with server default `'default'` on documents,
  document_versions, chunks and contradictions (existing rows keep
  working; they belong to the default tenant).
- Children are re-synced from their parent so the tenant invariant
  (version/chunk/contradiction tenant == owning document tenant) holds.
- Indexes for tenant filtering; composite unique (tenant_id, title).

`eval_runs` stays global (benchmark-level records, not tenant data).

downgrade() drops the columns/indexes (tenant assignment is lost —
expected for a schema rollback).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "003_tenant_id"
down_revision: str | None = "002_contradictions_phase3"
branch_labels: str | None = None
depends_on: str | None = None

TENANT_TABLES = ("documents", "document_versions", "chunks", "contradictions")


def upgrade() -> None:
    for table in TENANT_TABLES:
        op.add_column(
            table,
            sa.Column(
                "tenant_id",
                sa.String(64),
                nullable=False,
                server_default="default",
            ),
        )

    # Children inherit the tenant of their parent (data invariant).
    op.execute(
        """
        UPDATE document_versions dv
        SET tenant_id = d.tenant_id
        FROM documents d
        WHERE d.id = dv.document_id AND dv.tenant_id IS DISTINCT FROM d.tenant_id
        """
    )
    op.execute(
        """
        UPDATE chunks c
        SET tenant_id = dv.tenant_id
        FROM document_versions dv
        WHERE dv.id = c.version_id AND c.tenant_id IS DISTINCT FROM dv.tenant_id
        """
    )
    op.execute(
        """
        UPDATE contradictions ct
        SET tenant_id = c.tenant_id
        FROM chunks c
        WHERE c.id = ct.chunk_a_id AND ct.tenant_id IS DISTINCT FROM c.tenant_id
        """
    )

    for table in TENANT_TABLES:
        op.create_index(f"idx_{table}_tenant_id", table, ["tenant_id"])

    # A title may repeat across tenants, never inside one.
    op.create_unique_constraint("uq_documents_tenant_title", "documents", ["tenant_id", "title"])


def downgrade() -> None:
    op.drop_constraint("uq_documents_tenant_title", "documents", type_="unique")

    for table in reversed(TENANT_TABLES):
        op.drop_index(f"idx_{table}_tenant_id", table_name=table)
        op.drop_column(table, "tenant_id")

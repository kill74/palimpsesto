"""Tenant-consistency FKs, privilege tightening, uniqueness backstops.

Findings addressed (2026-12-12 swarm audit):

* ``app`` held ``GRANT ALL`` (TRUNCATE/TRIGGER/REFERENCES): TRUNCATE
  bypasses RLS, so one statement could wipe every tenant. Revoke the
  excess on existing tables (default privileges in the bootstrap SQL
  only cover future tables) and revoke sequence UPDATE (setval).
* ``audit_log`` append-only trigger was row-level only; the owner
  could still TRUNCATE it. Add a statement-level BEFORE TRUNCATE
  trigger reusing the 007 function.
* Bare-id FKs let child rows diverge from their parent's tenant
  (``version.tenant_id != document.tenant_id`` etc.: rows invisible to
  both tenants, parent RLS checks bypassed by FK cascade semantics).
  Replace them with composite ``(tenant_id, parent_id)`` FKs to the
  parent's ``(tenant_id, id)`` unique key, after aligning existing
  tenant values to their parents.
* Drop the duplicate ``ck_dv_valid_interval`` check an earlier
  revision of 006 created alongside 001's identical check.
* Uniqueness backstops the pipeline enforced only in code:
  ``chunks(version_id, position)``,
  ``document_versions(document_id, content_hash)``, canonical
  contradiction pair order ``chunk_a_id < chunk_b_id`` plus a partial
  unique index over open contradictions, chunk provenance checks.
  Pre-existing duplicates are deleted (keeping the lowest id) before
  the constraints land; contradictions pointing at deleted duplicate
  chunks cascade away with them.

SQLite (test-only) path: uniques/checks/partial index are applied;
composite FKs are skipped because SQLite cannot alter FKs in place
(create_all databases get them from the models directly).

Revision ID: 012_tenant_fk_privileges
Revises: 011_tenant_known_index
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "012_tenant_fk_privileges"
down_revision: str | None = "011_tenant_known_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OPEN_STATUSES = "('candidata', 'pendente', 'confirmada')"


def _drop_fk_by_column(table: str, column: str) -> None:
    """Drop the (first) FK constraint covering exactly ``column`` (PG)."""
    op.execute(
        f"""
        DO $mig$
        DECLARE cname text;
        BEGIN
            SELECT con.conname INTO cname
            FROM pg_constraint con
            JOIN pg_class rel ON rel.oid = con.conrelid
            WHERE rel.relname = '{table}' AND con.contype = 'f'
              AND con.conkey = ARRAY(
                  SELECT attnum FROM pg_attribute
                  WHERE attrelid = rel.oid AND attname = '{column}'
              )
            LIMIT 1;
            IF cname IS NOT NULL THEN
                EXECUTE format('ALTER TABLE {table} DROP CONSTRAINT %I', cname);
            END IF;
        END $mig$;
        """
    )


def _upgrade_pg() -> None:
    # --- Pre-clean cross-tenant corruption that alignment cannot fix.
    # Contradictions spanning two tenants are impossible by construction
    # (candidates are tenant-scoped); no tenant alignment can make the
    # composite FKs hold for them, so they are deleted outright.
    op.execute(
        """
        DELETE FROM contradictions k
        USING chunks a, chunks b
        WHERE a.id = k.chunk_a_id AND b.id = k.chunk_b_id AND a.tenant_id <> b.tenant_id
        """
    )
    # Misaligned versions whose belief would collide with an existing
    # current-belief row of the document's tenant under the exclusion
    # constraint are knowledge-closed first (kept, but no longer
    # current belief), so the alignment UPDATE cannot wedge the upgrade.
    op.execute(
        """
        UPDATE document_versions v
        SET known_to = v.known_from + interval '1 microsecond'
        FROM documents d
        WHERE d.id = v.document_id AND v.tenant_id <> d.tenant_id
          AND v.known_to IS NULL
          AND EXISTS (
              SELECT 1 FROM document_versions o
              WHERE o.document_id = v.document_id AND o.tenant_id = d.tenant_id
                AND o.id <> v.id AND o.known_to IS NULL
                AND daterange(o.valid_from, o.valid_to, '[)')
                    && daterange(v.valid_from, v.valid_to, '[)')
          )
        """
    )
    # --- Align tenant values to parents (composite-FK precondition).
    op.execute(
        """
        UPDATE document_versions v SET tenant_id = d.tenant_id
        FROM documents d WHERE d.id = v.document_id AND v.tenant_id <> d.tenant_id
        """
    )
    op.execute(
        """
        UPDATE chunks c SET tenant_id = v.tenant_id
        FROM document_versions v WHERE v.id = c.version_id AND c.tenant_id <> v.tenant_id
        """
    )
    op.execute(
        """
        UPDATE contradictions k SET tenant_id = c.tenant_id
        FROM chunks c WHERE c.id = k.chunk_a_id AND k.tenant_id <> c.tenant_id
        """
    )
    # --- Dedupe before unique constraints (keep lowest id).
    op.execute(
        """
        DELETE FROM chunks c USING chunks o
        WHERE c.id > o.id AND c.version_id = o.version_id AND c.position = o.position
        """
    )
    op.execute(
        """
        DELETE FROM document_versions v USING document_versions o
        WHERE v.id > o.id AND v.document_id = o.document_id
          AND v.content_hash = o.content_hash
        """
    )
    op.execute(
        """
        UPDATE contradictions
        SET chunk_a_id = chunk_b_id, chunk_b_id = chunk_a_id
        WHERE chunk_a_id > chunk_b_id
        """
    )
    op.execute(
        f"""
        DELETE FROM contradictions c USING contradictions o
        WHERE c.id > o.id AND c.chunk_a_id = o.chunk_a_id
          AND c.chunk_b_id = o.chunk_b_id AND c.mode IS NOT DISTINCT FROM o.mode
          AND c.status IN {_OPEN_STATUSES} AND o.status IN {_OPEN_STATUSES}
        """
    )
    # --- Drop the duplicate check from the pre-fix 006.
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT IF EXISTS ck_dv_valid_interval")
    # --- Replace bare-id FKs with composite tenant FKs.
    _drop_fk_by_column("document_versions", "document_id")
    _drop_fk_by_column("document_versions", "supersedes_id")
    _drop_fk_by_column("chunks", "version_id")
    _drop_fk_by_column("contradictions", "chunk_a_id")
    _drop_fk_by_column("contradictions", "chunk_b_id")
    op.create_unique_constraint("uq_documents_tenant_id_id", "documents", ["tenant_id", "id"])
    op.create_unique_constraint(
        "uq_document_versions_tenant_id_id",
        "document_versions",
        ["tenant_id", "id"],
    )
    op.create_unique_constraint("uq_chunks_tenant_id_id", "chunks", ["tenant_id", "id"])
    op.create_unique_constraint("uq_chunks_version_position", "chunks", ["version_id", "position"])
    op.create_unique_constraint(
        "uq_dv_document_content_hash",
        "document_versions",
        ["document_id", "content_hash"],
    )
    op.create_foreign_key(
        "fk_dv_document_tenant",
        "document_versions",
        "documents",
        ["tenant_id", "document_id"],
        ["tenant_id", "id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_dv_supersedes_set_null",
        "document_versions",
        "document_versions",
        ["supersedes_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_chunks_version_tenant",
        "chunks",
        "document_versions",
        ["tenant_id", "version_id"],
        ["tenant_id", "id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_contradictions_chunk_a_tenant",
        "contradictions",
        "chunks",
        ["tenant_id", "chunk_a_id"],
        ["tenant_id", "id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_contradictions_chunk_b_tenant",
        "contradictions",
        "chunks",
        ["tenant_id", "chunk_b_id"],
        ["tenant_id", "id"],
        ondelete="CASCADE",
    )
    # --- Ordering check + open-pair uniqueness. (The chunk provenance
    # checks ck_chunks_text_source/ck_chunks_ocr_confidence already
    # exist since migration 009; they are not recreated here.)
    op.create_check_constraint("ck_chunks_ordered", "contradictions", "chunk_a_id < chunk_b_id")
    op.execute(
        f"""
        CREATE UNIQUE INDEX uq_contradictions_open_pair
        ON contradictions (chunk_a_id, chunk_b_id, mode)
        WHERE status IN {_OPEN_STATUSES}
        """
    )
    # --- Privilege tightening (existing objects; defaults fixed in SQL).
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app') THEN
                EXECUTE 'REVOKE TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA public FROM app';
                EXECUTE 'REVOKE UPDATE ON ALL SEQUENCES IN SCHEMA public FROM app';
            END IF;
        END $$
        """
    )
    # --- audit_log: statement-level TRUNCATE protection.
    op.execute(
        """
        CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
        FOR EACH STATEMENT EXECUTE FUNCTION audit_log_append_only()
        """
    )


def _upgrade_sqlite() -> None:
    """SQLite: uniques/checks/partial index (composite FKs skipped)."""
    op.execute(
        """
        DELETE FROM chunks WHERE id NOT IN (
            SELECT MIN(id) FROM chunks GROUP BY version_id, position
        )
        """
    )
    op.execute(
        """
        DELETE FROM document_versions WHERE id NOT IN (
            SELECT MIN(id) FROM document_versions GROUP BY document_id, content_hash
        )
        """
    )
    # Contradiction order/dedupe parity with the PG path.
    op.execute(
        """
        UPDATE contradictions
        SET chunk_a_id = chunk_b_id, chunk_b_id = chunk_a_id
        WHERE chunk_a_id > chunk_b_id
        """
    )
    op.execute(
        """
        DELETE FROM contradictions WHERE id NOT IN (
            SELECT MIN(id) FROM contradictions
            WHERE status IN ('candidata', 'pendente', 'confirmada')
            GROUP BY chunk_a_id, chunk_b_id, mode
        ) AND status IN ('candidata', 'pendente', 'confirmada')
        """
    )
    # SQLite cannot ALTER TABLE ADD CONSTRAINT: batch mode recreates.
    with op.batch_alter_table("chunks") as batch_op:
        batch_op.create_unique_constraint("uq_chunks_version_position", ["version_id", "position"])
    with op.batch_alter_table("document_versions") as batch_op:
        batch_op.create_unique_constraint(
            "uq_dv_document_content_hash", ["document_id", "content_hash"]
        )
    with op.batch_alter_table("contradictions") as batch_op:
        batch_op.create_check_constraint("ck_chunks_ordered", "chunk_a_id < chunk_b_id")
    op.execute(
        f"""
        CREATE UNIQUE INDEX uq_contradictions_open_pair
        ON contradictions (chunk_a_id, chunk_b_id, mode)
        WHERE status IN {_OPEN_STATUSES}
        """
    )


def upgrade() -> None:
    """Apply tenant-FK/privilege/uniqueness hardening."""
    if op.get_bind().dialect.name == "postgresql":
        _upgrade_pg()
    else:
        _upgrade_sqlite()


def _downgrade_pg() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log")
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app') THEN
                EXECUTE 'GRANT TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA public TO app';
                EXECUTE 'GRANT UPDATE ON ALL SEQUENCES IN SCHEMA public TO app';
            END IF;
        END $$
        """
    )
    op.execute("DROP INDEX IF EXISTS uq_contradictions_open_pair")
    op.drop_constraint("ck_chunks_ordered", "contradictions", type_="check")
    # ck_chunks_text_source/ck_chunks_ocr_confidence belong to 009; keep.
    op.drop_constraint("fk_contradictions_chunk_b_tenant", "contradictions", type_="foreignkey")
    op.drop_constraint("fk_contradictions_chunk_a_tenant", "contradictions", type_="foreignkey")
    op.drop_constraint("fk_chunks_version_tenant", "chunks", type_="foreignkey")
    op.drop_constraint("fk_dv_supersedes_set_null", "document_versions", type_="foreignkey")
    op.drop_constraint("fk_dv_document_tenant", "document_versions", type_="foreignkey")
    op.drop_constraint("uq_dv_document_content_hash", "document_versions", type_="unique")
    op.drop_constraint("uq_chunks_version_position", "chunks", type_="unique")
    op.drop_constraint("uq_chunks_tenant_id_id", "chunks", type_="unique")
    op.drop_constraint("uq_document_versions_tenant_id_id", "document_versions", type_="unique")
    op.drop_constraint("uq_documents_tenant_id_id", "documents", type_="unique")
    op.create_foreign_key(
        "document_versions_document_id_fkey",
        "document_versions",
        "documents",
        ["document_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "document_versions_supersedes_id_fkey",
        "document_versions",
        "document_versions",
        ["supersedes_id"],
        ["id"],
    )
    op.create_foreign_key(
        "chunks_version_id_fkey",
        "chunks",
        "document_versions",
        ["version_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "contradictions_chunk_a_id_fkey",
        "contradictions",
        "chunks",
        ["chunk_a_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "contradictions_chunk_b_id_fkey",
        "contradictions",
        "chunks",
        ["chunk_b_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    """Reverse the hardening (restores the pre-012 FK shape and grants)."""
    if op.get_bind().dialect.name == "postgresql":
        _downgrade_pg()
    else:
        op.execute("DROP INDEX IF EXISTS uq_contradictions_open_pair")
        with op.batch_alter_table("contradictions") as batch_op:
            batch_op.drop_constraint("ck_chunks_ordered", type_="check")
        with op.batch_alter_table("document_versions") as batch_op:
            batch_op.drop_constraint("uq_dv_document_content_hash", type_="unique")
        with op.batch_alter_table("chunks") as batch_op:
            batch_op.drop_constraint("uq_chunks_version_position", type_="unique")

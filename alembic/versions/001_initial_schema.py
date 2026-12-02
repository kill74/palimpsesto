"""Initial schema.

Revision ID: 001_initial
Revises:
Create Date: 2024-01-01 00:00:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import TSVECTOR

# revision identifiers, used by Alembic.
revision: str = "001_initial"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Create pgvector extension
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # Create custom types
    op.execute("""
        CREATE TYPE version_status AS ENUM ('agendada', 'vigente', 'substituida', 'revogada')
    """)
    op.execute("""
        CREATE TYPE contradiction_status AS ENUM ('candidata', 'pendente', 'confirmada', 'rejeitada', 'descartada', 'resolvida')
    """)

    # Documents table
    op.create_table(
        "documents",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("source_uri", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # Document versions table
    op.create_table(
        "document_versions",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column(
            "document_id",
            sa.BigInteger,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version_no", sa.Integer, nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("valid_from", sa.Date, nullable=False),
        sa.Column("valid_to", sa.Date, nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("supersedes_id", sa.BigInteger, sa.ForeignKey("document_versions.id")),
        sa.Column(
            "status",
            sa.Enum("agendada", "vigente", "substituida", "revogada", name="version_status", create_type=False),
            nullable=False,
            server_default="agendada",
        ),
        sa.Column("raw_path", sa.Text, nullable=True),
        sa.UniqueConstraint("document_id", "version_no", name="uq_document_version"),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from", name="ck_valid_to_after_valid_from"
        ),
    )

    # Chunks table
    op.create_table(
        "chunks",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column(
            "version_id",
            sa.BigInteger,
            sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("section", sa.String(100), nullable=True),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("page", sa.Integer, nullable=True),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("embedding", Vector(1024), nullable=True),
        sa.Column("tsv", TSVECTOR, nullable=True),
    )

    # Indexes for performance
    op.create_index("idx_document_versions_document_id", "document_versions", ["document_id"])
    op.create_index("idx_document_versions_valid_from", "document_versions", ["valid_from"])
    op.create_index("idx_document_versions_valid_to", "document_versions", ["valid_to"])
    op.create_index("idx_document_versions_status", "document_versions", ["status"])
    op.create_index("idx_document_versions_content_hash", "document_versions", ["content_hash"])
    op.create_index("idx_document_versions_supersedes_id", "document_versions", ["supersedes_id"])

    op.create_index("idx_chunks_version_id", "chunks", ["version_id"])
    op.create_index("idx_chunks_position", "chunks", ["version_id", "position"])
    op.create_index("idx_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")
    op.create_index(
        "idx_chunks_embedding",
        "chunks",
        ["embedding"],
        postgresql_using="ivfflat",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_with={"lists": "100"},
    )

    # Contradictions table
    op.create_table(
        "contradictions",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column(
            "chunk_a_id",
            sa.BigInteger,
            sa.ForeignKey("chunks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chunk_b_id",
            sa.BigInteger,
            sa.ForeignKey("chunks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("nli_score", sa.Float, nullable=False),
        sa.Column("nli_label", sa.String(20), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "candidata",
                "pendente",
                "confirmada",
                "rejeitada",
                "descartada",
                "resolvida",
                name="contradiction_status",
                create_type=False,
            ),
            nullable=False,
            server_default="candidata",
        ),
        sa.Column("reviewed_by", sa.String(255), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("chunk_a_id != chunk_b_id", name="ck_chunks_different"),
    )

    # Eval runs table
    op.create_table(
        "eval_runs",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("config_json", sa.Text, nullable=False),
        sa.Column("metrics_json", sa.Text, nullable=False),
        sa.Column("git_sha", sa.String(40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # Create triggers and functions
    op.execute("""
        CREATE OR REPLACE FUNCTION chunks_tsv_trigger() RETURNS trigger AS $$
        BEGIN
            NEW.tsv := setweight(to_tsvector('portuguese', coalesce(NEW.section, '')), 'A') ||
                       setweight(to_tsvector('portuguese', coalesce(NEW.text, '')), 'B');
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql;
    """)

    op.execute("""
        CREATE TRIGGER chunks_tsv_update BEFORE INSERT OR UPDATE ON chunks
            FOR EACH ROW EXECUTE FUNCTION chunks_tsv_trigger();
    """)

    op.execute("""
        CREATE OR REPLACE FUNCTION update_updated_at_column() RETURNS trigger AS $$
        BEGIN
            NEW.updated_at = CURRENT_TIMESTAMP;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql;
    """)

    op.execute("""
        CREATE TRIGGER update_documents_updated_at BEFORE UPDATE ON documents
            FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();
    """)

    op.execute("""
        CREATE TRIGGER update_contradictions_updated_at BEFORE UPDATE ON contradictions
            FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();
    """)

    # Create function to get valid versions at a specific date
    op.execute("""
        CREATE OR REPLACE FUNCTION get_valid_versions_at(d DATE)
        RETURNS TABLE (
            version_id BIGINT,
            document_id BIGINT,
            version_no INTEGER,
            valid_from DATE,
            valid_to DATE,
            status version_status
        ) AS $$
        BEGIN
            RETURN QUERY
            SELECT 
                dv.id,
                dv.document_id,
                dv.version_no,
                dv.valid_from,
                dv.valid_to,
                dv.status
            FROM document_versions dv
            WHERE dv.valid_from <= d
              AND (dv.valid_to IS NULL OR d < dv.valid_to)
              AND dv.status != 'revogada'
            ORDER BY dv.document_id, dv.version_no;
        END
        $$ LANGUAGE plpgsql;
    """)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("eval_runs")
    op.drop_table("contradictions")
    op.drop_table("chunks")
    op.drop_table("document_versions")
    op.drop_table("documents")
    op.execute("DROP FUNCTION IF EXISTS get_valid_versions_at(DATE)")
    op.execute("DROP FUNCTION IF EXISTS update_updated_at_column()")
    op.execute("DROP FUNCTION IF EXISTS chunks_tsv_trigger()")
    op.execute("DROP TYPE IF EXISTS contradiction_status")
    op.execute("DROP TYPE IF EXISTS version_status")

"""Database models using SQLAlchemy 2.0 with type annotations."""

from __future__ import annotations

import enum
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)


class Base(DeclarativeBase):
    """Base class for all database models."""

    pass


# SQLite (unit tests) cannot autoincrement BIGINT primary keys; Postgres
# keeps BIGINT, matching migration 001.
BigIntId = BigInteger().with_variant(Integer, "sqlite")


class VersionStatus(str, enum.Enum):
    """Status of a document version."""

    AGENDADA = "agendada"
    VIGENTE = "vigente"
    SUBSTITUIDA = "substituida"
    REVOGADA = "revogada"


class ContradictionStatus(str, enum.Enum):
    """Status of a contradiction candidate."""

    CANDIDATA = "candidata"
    PENDENTE = "pendente"
    CONFIRMADA = "confirmada"
    REJEITADA = "rejeitada"
    DESCARTADA = "descartada"
    RESOLVIDA = "resolvida"


class Document(Base):
    """A document entity (e.g., 'Regulamento de Férias')."""

    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("tenant_id", "title", name="uq_documents_tenant_title"),)

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    tenant_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="default", server_default="default"
    )
    source_uri: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    versions: Mapped[list[DocumentVersion]] = relationship(
        "DocumentVersion",
        back_populates="document",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        """Developer-friendly repr."""
        return f"<Document(id={self.id}, title='{self.title}')>"


class DocumentVersion(Base):
    """A specific version of a document with temporal validity."""

    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_no", name="uq_document_version"),
        CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from",
            name="ck_valid_to_after_valid_from",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    tenant_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="default", server_default="default"
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    valid_from: Mapped[date] = mapped_column(nullable=False)
    valid_to: Mapped[date | None] = mapped_column(nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Knowledge (transaction) time [known_from, known_to): known_to NULL = current
    # belief. See docs/adr/0002-bitemporal-known-time.md.
    known_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    known_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    supersedes_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("document_versions.id")
    )
    status: Mapped[VersionStatus] = mapped_column(
        Enum(VersionStatus, name="version_status", values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=VersionStatus.AGENDADA,
    )
    raw_path: Mapped[str | None] = mapped_column(Text)

    # Relationships
    document: Mapped[Document] = relationship("Document", back_populates="versions")
    supersedes: Mapped[DocumentVersion | None] = relationship(
        "DocumentVersion", remote_side=[id], foreign_keys=[supersedes_id]
    )
    chunks: Mapped[list[Chunk]] = relationship(
        "Chunk",
        back_populates="version",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        """Developer-friendly repr."""
        return (
            f"<DocumentVersion(id={self.id}, doc={self.document_id}, "
            f"v={self.version_no}, valid_from={self.valid_from}, "
            f"valid_to={self.valid_to}, status={self.status})>"
        )

    def is_valid_at(self, d: date) -> bool:
        """Check if this version is valid at date d."""
        if d < self.valid_from:
            return False
        return not (self.valid_to is not None and d >= self.valid_to)


class Chunk(Base):
    """A text chunk extracted from a document version."""

    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("document_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    tenant_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="default", server_default="default"
    )
    section: Mapped[str | None] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    text_source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="native", server_default="native"
    )
    ocr_confidence: Mapped[float | None] = mapped_column(Float)
    ocr_engine: Mapped[str | None] = mapped_column(String(64))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))

    # Relationships
    version: Mapped[DocumentVersion] = relationship("DocumentVersion", back_populates="chunks")

    def __repr__(self) -> str:
        """Developer-friendly repr."""
        return f"<Chunk(id={self.id}, version={self.version_id}, section='{self.section}')>"


class Contradiction(Base):
    """A detected contradiction between two chunks."""

    __tablename__ = "contradictions"
    __table_args__ = (CheckConstraint("chunk_a_id != chunk_b_id", name="ck_chunks_different"),)

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    chunk_a_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("chunks.id", ondelete="CASCADE"), nullable=False
    )
    chunk_b_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("chunks.id", ondelete="CASCADE"), nullable=False
    )
    tenant_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="default", server_default="default"
    )
    nli_score: Mapped[float] = mapped_column(Float, nullable=False)
    nli_label: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[ContradictionStatus] = mapped_column(
        Enum(
            ContradictionStatus,
            name="contradiction_status",
            values_callable=lambda x: [e.value for e in x],
        ),
        nullable=False,
        default=ContradictionStatus.CANDIDATA,
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(255))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Phase 3 (additive; Fase 2.5 Q-B1 approved)
    nli_status: Mapped[str | None] = mapped_column(String(20))
    mode: Mapped[str | None] = mapped_column(String(20))
    nli_score_ab: Mapped[float | None] = mapped_column(Float)
    nli_score_ba: Mapped[float | None] = mapped_column(Float)
    as_of: Mapped[date | None] = mapped_column(nullable=True)
    # JSONB on PostgreSQL (indexable/operators); plain JSON on SQLite tests.
    signals: Mapped[object | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    chunk_a: Mapped[Chunk] = relationship("Chunk", foreign_keys=[chunk_a_id])
    chunk_b: Mapped[Chunk] = relationship("Chunk", foreign_keys=[chunk_b_id])

    def __repr__(self) -> str:
        """Developer-friendly repr."""
        return (
            f"<Contradiction(id={self.id}, a={self.chunk_a_id}, "
            f"b={self.chunk_b_id}, score={self.nli_score}, "
            f"status={self.status})>"
        )


class AuditLog(Base):
    """Append-only record of data-lifecycle actions (no content or secrets)."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="default", server_default="default"
    )
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    scope: Mapped[str | None] = mapped_column(String(200))
    counts: Mapped[object | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=True
    )
    request_id: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        """Developer-friendly repr."""
        return f"<AuditLog(id={self.id}, action='{self.action}', tenant='{self.tenant_id}')>"


class SharePointSyncState(Base):
    """Resumable, tenant-scoped SharePoint delta state (token + item keys)."""

    __tablename__ = "sharepoint_sync_state"
    __table_args__ = (UniqueConstraint("tenant_id", "drive_id", name="uq_sync_state_tenant_drive"),)

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="default", server_default="default"
    )
    drive_id: Mapped[str] = mapped_column(String(200), nullable=False)
    delta_token: Mapped[str | None] = mapped_column(Text)
    item_keys: Mapped[object] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict, server_default="{}"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:
        """Developer-friendly repr."""
        return f"<SharePointSyncState(tenant='{self.tenant_id}', drive='{self.drive_id}')>"


class EvalRun(Base):
    """Evaluation run record for benchmarking."""

    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    config_json: Mapped[str] = mapped_column(Text, nullable=False)  # JSON string
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False)  # JSON string
    git_sha: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        """Developer-friendly repr."""
        return f"<EvalRun(id={self.id}, git_sha='{self.git_sha}')>"

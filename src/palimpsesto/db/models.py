"""SQLAlchemy 2.0 ORM models: documents, versions, chunks, contradictions.

Design invariants
-----------------
Bitemporal time (``DocumentVersion``). Every version carries two
independent half-open ranges:

* Valid time ``[valid_from, valid_to)`` — when the content legally
  applies. ``valid_to IS NULL`` means open-ended (in force until further
  notice), never "unknown".
* Knowledge (transaction) time ``[known_from, known_to)`` — when the
  system held this belief. ``known_to IS NULL`` means *current belief*;
  a successor belief closes the predecessor by setting its ``known_to``
  (the superseded row is kept so "what did we believe on date X?" stays
  answerable — see ``docs/adr/0002-bitemporal-known-time.md``).

Where constraints live (important drift boundary): the ORM declares the
uniqueness rules, the interval/order/provenance checks
(``ck_valid_to_after_valid_from``, ``ck_dv_known_interval``,
``ck_chunks_different``, ``ck_chunks_ordered``, ``ck_chunks_text_source``,
``ck_chunks_ocr_confidence``), composite tenant-consistency FKs
(``(tenant_id, parent_id)`` references parent ``(tenant_id, id)`` so a
child row can never point cross-tenant), uniqueness backstops
(``uq_chunks_version_position``, ``uq_dv_document_content_hash``, the
partial ``uq_contradictions_open_pair``), and the contradiction indexes
-- all mirrored by migrations for migrated databases. What exists
**only in migrated PostgreSQL databases** is the exclusion constraint
``excl_dv_current_valid_overlap`` (no two current-belief rows of one
document may have overlapping valid ranges; GiST + ``btree_gist``,
migration 006) and ``idx_dv_document_valid_known``. A database built
with ``Base.metadata.create_all()`` (SQLite tests) therefore has
*weaker* guarantees than production in that one respect: application
code must not assume the database rejects overlapping current-belief
ranges there.

Tenant scoping: every product table — ``EvalRun`` included (benchmark
runs became tenant-scoped in migration 013) — carries ``tenant_id`` with
a Python and server default of ``"default"`` so unscoped (test/CLI)
inserts keep working; tenant-scoped sessions overwrite/verify it (see
``palimpsesto.db.session``), and tenant discovery in data-lifecycle
(export/erasure) covers ``EvalRun`` like any other tenant table.

Relationships use SQLAlchemy's default ``lazy="select"`` on purpose:
eager ``selectin`` loading would drag every version (and, once touched,
every chunk with its 1024-dim embedding) into each parent query even
though production code reads these collections only on explicit demand.
"""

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
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)


class Base(DeclarativeBase):
    """Registry base holding the metadata of every table in this module.

    ``Base.metadata`` is the single table registry consumed by Alembic
    autogenerate, ``create_all``/``drop_all``, and data-lifecycle's
    tenant-table discovery (export/erasure add a table automatically by
    adding a ``tenant_id`` column — see ``palimpsesto.data_lifecycle``).
    """

    pass


# SQLite (unit tests) cannot autoincrement BIGINT primary keys, so the PK
# type degrades to INTEGER there; PostgreSQL keeps BIGINT, matching
# migration 001. Only PK columns use this variant — FK columns stay
# BigInteger, which SQLite tolerates via type affinity.
BigIntId = BigInteger().with_variant(Integer, "sqlite")


class VersionStatus(str, enum.Enum):
    """Lifecycle status of a ``DocumentVersion``, stored by value in the DB.

    ``AGENDADA`` = scheduled (``valid_from`` is in the future);
    ``VIGENTE`` = currently in force; ``SUBSTITUIDA`` = replaced by a
    successor version; ``REVOGADA`` = revoked/withdrawn. Ingestion drives
    the transitions (see ``ingest/pipeline.py``); the enum itself enforces
    nothing beyond the stored value, and retrieval filters on valid time
    ranges rather than trusting this column alone.
    """

    AGENDADA = "agendada"
    VIGENTE = "vigente"
    SUBSTITUIDA = "substituida"
    REVOGADA = "revogada"


class ContradictionStatus(str, enum.Enum):
    """Review lifecycle of a ``Contradiction`` candidate, stored by value.

    ``CANDIDATA`` (machine-detected) may go to ``PENDENTE`` (awaiting or
    under human review) or ``DESCARTADA``; ``PENDENTE`` resolves to
    ``CONFIRMADA`` or ``REJEITADA``; a confirmed contradiction can later
    become ``RESOLVIDA`` or be sent back to ``PENDENTE``. The allowed
    transitions live in ``contradictions/states.py``, not in this enum.
    """

    CANDIDATA = "candidata"
    PENDENTE = "pendente"
    CONFIRMADA = "confirmada"
    REJEITADA = "rejeitada"
    DESCARTADA = "descartada"
    RESOLVIDA = "resolvida"


class Document(Base):
    """A logical document (e.g. 'Regulamento de Férias') owning its versions.

    Identity is ``(tenant_id, title)``: titles must be unique per tenant
    (``uq_documents_tenant_title``), which is what file/URL ingestion
    upserts against. Content lives on ``DocumentVersion`` rows — this
    table holds only identity/provenance (``source_uri``), so deleting a
    document cascades to versions, chunks and contradictions.
    """

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "title", name="uq_documents_tenant_title"),
        # One local document per (tenant, remote source identity).
        Index(
            "uq_documents_source_uri",
            "tenant_id",
            "source_uri",
            unique=True,
            postgresql_where=text("source_uri IS NOT NULL"),
            sqlite_where=text("source_uri IS NOT NULL"),
        ),
        # Referenced by document_versions' composite tenant FK.
        UniqueConstraint("tenant_id", "id", name="uq_documents_tenant_id_id"),
    )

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

    # Default lazy="select" (no eager loading): production code never
    # reads this collection implicitly, and selectin would silently drag
    # every version — and, once versions are loaded, their chunks with
    # 1024-dim embeddings — into every Document query.
    versions: Mapped[list[DocumentVersion]] = relationship(
        "DocumentVersion",
        back_populates="document",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        """Return a debug representation identifying the row."""
        return f"<Document(id={self.id}, title='{self.title}')>"


class DocumentVersion(Base):
    """One content revision of a ``Document``, with bitemporal ranges.

    ``version_no`` is unique per document (``uq_document_version``) and
    ``content_hash`` fingerprints the content. Two ranges describe it:

    * Valid time ``[valid_from, valid_to)`` (dates): when this content
      applies. ``valid_to=None`` is open-ended. The ORM check
      ``ck_valid_to_after_valid_from`` rejects empty/inverted ranges
      (``valid_to`` must be strictly after ``valid_from`` when set).
    * Knowledge time ``[known_from, known_to)`` (timestamps): when the
      system believed this row. ``known_to=None`` = current belief.
      Closing a belief sets ``known_to`` instead of deleting the row, so
      historical ("as known at T") queries remain possible. The matching
      check constraint is declared here (and in migration 006); the
      current-belief overlap exclusion exists only in PostgreSQL --
      see the module docstring.

    ``supersedes_id`` points at the version this one replaces (its
    knowledge-time predecessor), independently of the valid-time chain.
    """

    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_no", name="uq_document_version"),
        # Referenced by chunks' composite tenant FK.
        UniqueConstraint("tenant_id", "id", name="uq_document_versions_tenant_id_id"),
        # Hash dedup is enforced by the pipeline; this is the DB
        # backstop so concurrent identical ingests cannot create two
        # rows (which then broke _find_version_by_hash forever).
        UniqueConstraint("document_id", "content_hash", name="uq_dv_document_content_hash"),
        CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from",
            name="ck_valid_to_after_valid_from",
        ),
        CheckConstraint(
            "known_to IS NULL OR known_to > known_from",
            name="ck_dv_known_interval",
        ),
        # Tenant consistency: a version's tenant must equal its
        # document's tenant (bare-id FKs let explicit inserts diverge).
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_dv_document_tenant",
        ),
        Index("idx_dv_tenant_known_from", "tenant_id", "known_from"),
    )

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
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
    # belief. known_from defaults to ingestion time (server_default now())
    # and is normally backfilled from ingested_at by migration 006; rows
    # are closed (known_to set) when a successor belief is learned, never
    # deleted. See docs/adr/0002-bitemporal-known-time.md.
    known_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    known_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    supersedes_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("document_versions.id", ondelete="SET NULL")
    )
    status: Mapped[VersionStatus] = mapped_column(
        Enum(VersionStatus, name="version_status", values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=VersionStatus.AGENDADA,
        server_default="agendada",
    )
    raw_path: Mapped[str | None] = mapped_column(Text)

    # Relationships (default lazy="select" — see the note on Document).
    document: Mapped[Document] = relationship("Document", back_populates="versions")
    supersedes: Mapped[DocumentVersion | None] = relationship(
        "DocumentVersion", remote_side=[id], foreign_keys=[supersedes_id]
    )
    chunks: Mapped[list[Chunk]] = relationship(
        "Chunk",
        back_populates="version",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        """Return a debug representation identifying the row."""
        return (
            f"<DocumentVersion(id={self.id}, doc={self.document_id}, "
            f"v={self.version_no}, valid_from={self.valid_from}, "
            f"valid_to={self.valid_to}, status={self.status})>"
        )

    def is_valid_at(self, d: date) -> bool:
        """Return whether this version's valid-time range covers ``d``.

        Pure predicate over the already-loaded row: valid time is the
        half-open range ``[valid_from, valid_to)``, so ``valid_from``
        itself counts as valid and ``valid_to`` itself does not; a
        ``None`` ``valid_to`` is open-ended. It deliberately ignores
        knowledge time (``known_from``/``known_to``) and ``status`` —
        "valid *and believed* at" filters are the caller's job (see
        ``retrieval/temporal.py``).

        Args:
            d: Date to test against the valid-time range.

        Returns:
            True iff ``valid_from <= d < valid_to`` (or ``valid_to`` is
            NULL and ``d >= valid_from``).
        """
        if d < self.valid_from:
            return False
        return not (self.valid_to is not None and d >= self.valid_to)


class Chunk(Base):
    """A text segment of a ``DocumentVersion``, with its embedding.

    ``position`` orders chunks within the version; ``page``/``section``
    locate the text for citations. ``text_source`` is ``"native"`` for
    embedded text or ``"ocr"`` for OCR-extracted text, in which case
    ``ocr_confidence``/``ocr_engine`` record provenance (both NULL for
    native text) so low-confidence pages can be flagged downstream.

    ``embedding`` is fixed at 1024 dimensions (the ``bge-m3`` width);
    changing ``PALIMPSESTO_EMBEDDING_DIM`` does not resize this column.
    """

    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("version_id", "position", name="uq_chunks_version_position"),
        # Referenced by contradictions' composite tenant FKs.
        UniqueConstraint("tenant_id", "id", name="uq_chunks_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "version_id"],
            ["document_versions.tenant_id", "document_versions.id"],
            ondelete="CASCADE",
            name="fk_chunks_version_tenant",
        ),
        CheckConstraint("text_source IN ('native', 'ocr')", name="ck_chunks_text_source"),
        CheckConstraint(
            "ocr_confidence IS NULL OR (ocr_confidence >= 0 AND ocr_confidence <= 1)",
            name="ck_chunks_ocr_confidence",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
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
        """Return a debug representation identifying the row."""
        return f"<Chunk(id={self.id}, version={self.version_id}, section='{self.section}')>"


class Contradiction(Base):
    """A detected contradiction between two chunks (``chunk_a`` vs ``chunk_b``).

    ``ck_chunks_different`` forbids self-contradictions. ``nli_score`` /
    ``nli_label`` hold the primary NLI verdict; the Phase-3 additive
    fields record how it was reached: ``nli_status``/``mode`` (backend
    and detection mode), the directional scores ``nli_score_ab``
    (A→B) and ``nli_score_ba`` (B→A) — NLI is asymmetric, so both
    directions are kept — ``as_of`` (the valid date the comparison was
    made as-of, when the detector was run temporally), and ``signals``
    (JSON list of what fired, e.g. ``nli_contradiction``,
    ``numeric_conflict``, ``nli_unavailable``).

    Indexes serve the hot reads: ``chunk_a_id+status`` /
    ``chunk_b_id+status`` for the /ask warning lookup (contradictions
    touching the chunks about to be cited) and
    ``tenant_id+status+created_at`` for tenant-scoped list
    filtering/ordering. They are declared here and in migration 010 for
    already-migrated databases.
    """

    __tablename__ = "contradictions"
    __table_args__ = (
        CheckConstraint("chunk_a_id != chunk_b_id", name="ck_chunks_different"),
        # Canonical pair order (a < b) so (1,2) and (2,1) are one row,
        # enforced by the partial unique index below for open states.
        CheckConstraint("chunk_a_id < chunk_b_id", name="ck_chunks_ordered"),
        ForeignKeyConstraint(
            ["tenant_id", "chunk_a_id"],
            ["chunks.tenant_id", "chunks.id"],
            ondelete="CASCADE",
            name="fk_contradictions_chunk_a_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "chunk_b_id"],
            ["chunks.tenant_id", "chunks.id"],
            ondelete="CASCADE",
            name="fk_contradictions_chunk_b_tenant",
        ),
        # /ask warning lookup + contradiction list filters/order (also in
        # migration 010 for migrated databases).
        Index("ix_contradictions_chunk_a_status", "chunk_a_id", "status"),
        Index("ix_contradictions_chunk_b_status", "chunk_b_id", "status"),
        Index("ix_contradictions_tenant_status_created", "tenant_id", "status", "created_at"),
        # DB backstop for the service-level check-then-insert dedup:
        # concurrent scans cannot create duplicate OPEN rows. The
        # COALESCE expression makes NULL-mode rows dedupe too (a plain
        # unique index treats NULLs as distinct and would let them in).
        Index(
            "uq_contradictions_open_pair",
            "chunk_a_id",
            "chunk_b_id",
            text("coalesce(mode, '')"),
            unique=True,
            postgresql_where=text("status IN ('candidata', 'pendente', 'confirmada')"),
            sqlite_where=text("status IN ('candidata', 'pendente', 'confirmada')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    chunk_a_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chunk_b_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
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
        server_default="candidata",
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(255))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Phase-3 additive detection provenance (nullable: older rows and
    # rows from the primary detector leave these unset).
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
        """Return a debug representation identifying the row."""
        return (
            f"<Contradiction(id={self.id}, a={self.chunk_a_id}, "
            f"b={self.chunk_b_id}, score={self.nli_score}, "
            f"status={self.status})>"
        )


class AuditLog(Base):
    """Append-only record of data-lifecycle actions (no content or secrets).

    Append-only is enforced in migrated PostgreSQL databases by a
    BEFORE UPDATE/DELETE/TRUNCATE trigger (migration 007, extended by
    012) plus revoked UPDATE/DELETE/TRUNCATE grants for ``app``, and by
    erasure policy (``ERASE_EXEMPT`` keeps these rows when a tenant is
    erased). ``create_all`` databases have no trigger — the writers
    (insert + flush in ``data_lifecycle.write_audit``) are the only
    guard there. ``counts`` stores per-table row counts only, so the
    audit trail itself never becomes a copy of the erased content.
    """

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
        """Return a debug representation identifying the row."""
        return f"<AuditLog(id={self.id}, action='{self.action}', tenant='{self.tenant_id}')>"


class SharePointSyncState(Base):
    """Resumable, tenant-scoped SharePoint delta-sync state, one row per drive.

    ``delta_token`` is the opaque Graph delta cursor persisted after each
    successful sync so an interrupted run resumes instead of restarting;
    ``item_keys`` maps remote item ids to the local state needed to
    detect changes on the next run. Uniqueness is ``(tenant_id,
    drive_id)`` — the same drive synced by two tenants keeps two rows.
    """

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
        """Return a debug representation identifying the row."""
        return f"<SharePointSyncState(tenant='{self.tenant_id}', drive='{self.drive_id}')>"


class EvalRun(Base):
    """One benchmarking/evaluation run (config + metrics snapshots).

    Tenant-scoped since migration 013 (``tenant_id`` with the usual
    ``"default"`` Python/server defaults): the tenant-scoping listener
    stamps and filters it like any other tenant table, and
    data-lifecycle's export/erasure discovery covers it. Existing rows
    were backfilled to ``"default"`` by the migration.
    ``config_json`` / ``metrics_json`` are plain Text columns (not
    JSON/JSONB): this module treats run payloads as opaque snapshots
    and never queries inside them.
    """

    __tablename__ = "eval_runs"
    __table_args__ = (Index("idx_eval_runs_tenant_created_at", "tenant_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="default", server_default="default"
    )
    config_json: Mapped[str] = mapped_column(Text, nullable=False)  # JSON string
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False)  # JSON string
    git_sha: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        """Return a debug representation identifying the row."""
        return f"<EvalRun(id={self.id}, git_sha='{self.git_sha}')>"

"""Pydantic request/response schemas for the HTTP API boundary.

Two jobs, and the split matters for error semantics:

- *Requests* validate at the edge. Anything rejected here becomes a
  FastAPI 422 before handler code runs, so handlers may trust the
  stated constraints (lengths, ranges, timezone-aware non-future
  ``known_as_of``, non-inverted validity intervals). Rules that encode
  business invariants, notably the version validity interval,
  live here rather than in a database check constraint so failures
  surface as client 422s instead of being misreported downstream as
  retryable ingestion conflicts.
- *Responses* are serialization shapes. Several read handlers return
  ORM objects and rely on ``from_attributes`` (see the ``Config``
  classes) plus ``response_model`` to project them onto these models;
  adding a field here is therefore a public API change, and fields
  with defaults (OCR confidence, NLI availability, alignment mode)
  are the compatibility surface for degraded/extractor-fallback data.

Temporal vocabulary used throughout: ``as_of`` is a *valid-time* date
(what was true then) while ``known_as_of`` is a *knowledge-time*
instant (what the system believed at that moment, timezone-aware UTC,
never in the future). Both are optional; handlers default ``as_of``
to today and treat an absent ``known_as_of`` as "now".
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

# IDs/version numbers bind against BigInteger columns: values beyond
# int64 overflow the DB driver binding and surfaced as unhandled 500s
# instead of clean 422s, so every id field is capped here.
I64_MAX = 2**63 - 1


def _validate_known_as_of(value: datetime | None) -> datetime | None:
    """Validate one optional knowledge-time instant.

    Args:
        value: Client-supplied ``known_as_of``, or None for "now"
            (the retriever's default), which always passes.

    Returns:
        The unchanged value when valid.

    Raises:
        ValueError: When the instant is timezone-naive (ambiguous --
            never guess a zone) or in the future (knowledge from later
            than now cannot exist; accepting it would silently widen
            the temporal window). Pydantic surfaces this as a 422.
    """
    if value is None:
        return value
    if value.tzinfo is None:
        raise ValueError("known_as_of must be timezone-aware (UTC)")
    if value > datetime.now(UTC):
        raise ValueError("known_as_of must not be in the future")
    return value


class DocumentCreate(BaseModel):
    """Payload for creating a document (editor role or above).

    ``title`` doubles as the human identity of the document: the route
    rejects an exact duplicate title within the caller's tenant with
    409, so clients should treat titles as stable, unique-per-tenant
    keys rather than free-form labels.
    """

    title: str = Field(..., min_length=1, max_length=500)
    source_uri: str | None = Field(None, max_length=2048)


class DocumentResponse(BaseModel):
    """Document projection returned by the document endpoints.

    Built from ORM objects via ``from_attributes``; ``source_uri`` is
    provenance metadata copied onto versions at ingestion time and
    may be None for locally created documents.
    """

    id: int
    title: str
    source_uri: str | None
    created_at: datetime
    updated_at: datetime

    class Config:
        """Allow construction from ORM objects (``model_validate``)."""

        from_attributes = True


class VersionCreate(BaseModel):
    """Payload for ingesting a new version of a document (editor+).

    ``file_path`` is resolved by the route inside the caller's tenant
    ingest directory (``data/<tenant>/incoming``; paths outside it --
    including other tenants' trees and the snapshots tree -- or missing
    files are rejected with 400 before ingestion starts) and
    ``version_no`` must be unused for the document (409 otherwise --
    versions are immutable once created).
    """

    # PG column is Integer (int4): cap there so 422 beats a 503 at insert.
    version_no: int = Field(..., ge=1, le=2_147_483_647)
    valid_from: date
    valid_to: date | None = None
    file_path: str = Field(..., max_length=2048, description="Path to the document file")

    @model_validator(mode="after")
    def _check_validity_interval(self) -> VersionCreate:
        """Reject empty or inverted validity intervals for this version.

        Returns:
            ``self`` unchanged when ``valid_to`` is absent (open-ended)
            or strictly after ``valid_from``.

        Raises:
            ValueError: When ``valid_to <= valid_from`` -- an empty
                interval can never be retrieved. Enforced here so the
                client gets a 422, not a downstream ingestion failure
                misreported as a retryable concurrency conflict.
        """
        if self.valid_to is not None and self.valid_to <= self.valid_from:
            raise ValueError("valid_to must be after valid_from")
        return self


class VersionResponse(BaseModel):
    """Version projection returned by version and diff endpoints.

    ``valid_from``/``valid_to`` delimit the document's period of truth
    (``valid_to=None`` means still current); ``content_hash`` identifies
    the ingested bytes, ``status`` is the ingestion lifecycle state,
    and ``raw_path`` points at retained raw content when present.
    """

    id: int
    document_id: int
    version_no: int
    content_hash: str
    valid_from: date
    valid_to: date | None
    ingested_at: datetime
    supersedes_id: int | None
    status: str
    raw_path: str | None

    class Config:
        """Allow construction from ORM objects (``model_validate``)."""

        from_attributes = True


class SearchRequest(BaseModel):
    """Body-shaped search payload (note: ``GET /search`` takes query params).

    Retained as the canonical validation shape for the search
    parameters -- in particular the ``known_as_of`` rules -- even
    though the live search route binds the same parameters as query
    arguments and applies the identical checks itself.
    """

    query: str = Field(..., min_length=1, max_length=4000)
    as_of: date | None = Field(None, description="Date for temporal filtering")
    top_k: int | None = Field(None, ge=1, le=100)
    min_score: float | None = Field(None, ge=0.0, le=1.0)
    hybrid_alpha: float | None = Field(None, ge=0.0, le=1.0)
    known_as_of: datetime | None = Field(
        None, description="Knowledge-time instant (UTC): what the system believed then"
    )

    @field_validator("known_as_of")
    @classmethod
    def _check_known_as_of(cls, value: datetime | None) -> datetime | None:
        """Validate ``known_as_of`` via the shared knowledge-time rule.

        Args:
            value: Supplied knowledge-time instant, or None.

        Returns:
            The validated instant (see ``_validate_known_as_of`` for the
            rule). Raises ``ValueError`` on naive/future instants, which
            Pydantic surfaces as a 422.
        """
        return _validate_known_as_of(value)


class SearchResultResponse(BaseModel):
    """One retrieved chunk in a search response.

    ``score`` is the hybrid retrieval score the caller may threshold on
    via ``min_score``; ``text_source``/``ocr_confidence``/
    ``low_confidence`` describe extraction provenance so consumers can
    distrust OCR-degraded text explicitly instead of uniformly.
    """

    chunk_id: int
    document_id: int
    document_title: str
    version_id: int
    version_no: int
    valid_from: date
    valid_to: date | None
    section: str | None
    position: int
    page: int | None
    text: str
    score: float
    text_source: str = "native"
    ocr_confidence: float | None = None
    low_confidence: bool = False
    metadata: dict[str, Any]


class SearchResponse(BaseModel):
    """Search envelope: echoed ``query``/effective ``as_of``, hits, ``total``.

    ``total`` is the number of results *returned* (bounded by
    ``top_k``), not a corpus-wide match count -- there is no separate
    count query behind this endpoint.
    """

    query: str
    as_of: date
    results: list[SearchResultResponse]
    total: int


# Ask schemas
class AskRequest(BaseModel):
    """Payload for ``POST /ask`` (reader role or above).

    ``confidence_threshold`` doubles as the retrieval ``min_score``
    floor (route default 0.3 when omitted): chunks scoring below it
    never reach the LLM, so raising it trades recall for precision
    before generation rather than filtering afterwards.
    """

    question: str = Field(..., min_length=1, max_length=4000)
    as_of: date | None = Field(None, description="Date for temporal filtering")
    confidence_threshold: float | None = Field(None, ge=0.0, le=1.0)
    known_as_of: datetime | None = Field(
        None, description="Knowledge-time instant (UTC): what the system believed then"
    )

    @field_validator("known_as_of")
    @classmethod
    def _check_known_as_of(cls, value: datetime | None) -> datetime | None:
        """Validate ``known_as_of`` via the shared knowledge-time rule.

        Args:
            value: Supplied knowledge-time instant, or None.

        Returns:
            The validated instant (see ``_validate_known_as_of`` for the
            rule). Raises ``ValueError`` on naive/future instants, which
            Pydantic surfaces as a 422.
        """
        return _validate_known_as_of(value)


class SourceResponse(BaseModel):
    """Citation attached to an ask answer: document, version, validity.

    ``excerpt`` is truncated to roughly the first 500 characters of the
    chunk by the route, and ``section``/``page`` are None when the
    source document structure did not provide them.
    """

    document: str
    version: int
    section: str | None
    page: int | None
    valid_from: date
    valid_to: date | None
    excerpt: str


class WarningResponse(BaseModel):
    """Non-fatal caveat on an ask answer (never an HTTP error).

    ``type`` discriminates the meaning: ``multiple_versions`` (sources
    span versions), ``possible_contradiction`` (with
    ``contradiction_id`` set, populated from the contradictions table),
    or ``error`` (sanitized internal failure -- see the ask route).
    Unknown types must be ignored by clients, not treated as errors.
    """

    type: str
    message: str
    contradiction_id: int | None = None


class AskResponse(BaseModel):
    """Answer envelope for ``POST /ask`` -- always HTTP 200 by design.

    Even internal failures return this shape with
    ``confidence="no_evidence"`` and an ``error`` warning (the route
    sanitizes exceptions instead of returning 5xx), so clients must
    branch on ``confidence``/``warnings``, not on the HTTP status.
    ``confidence`` is one of ``high``/``low``/``no_evidence`` and is
    derived from the top retrieval score, not from model self-report.
    """

    answer: str
    as_of: date | None
    confidence: str = Field(..., pattern="^(high|low|no_evidence)$")
    sources: list[SourceResponse]
    warnings: list[WarningResponse]
    metadata: dict[str, Any] = Field(default_factory=dict)


# Evidence pack schemas
class EvidenceRequest(BaseModel):
    """Payload for ``POST /evidence`` (reader role or above).

    Every retrieval knob is optional and falls back to the configured
    settings default (``retrieval_top_k`` / ``retrieval_min_score`` /
    ``hybrid_alpha``) when omitted; an explicit ``0`` for
    ``hybrid_alpha`` (pure BM25) or ``min_score`` is honoured, never
    treated as unset.
    """

    question: str = Field(..., min_length=1, max_length=4000)
    as_of: date | None = Field(None, description="Date for temporal filtering")
    known_as_of: datetime | None = Field(
        None, description="Knowledge-time instant (UTC): what the system believed then"
    )
    top_k: int | None = Field(None, ge=1, le=100)
    min_score: float | None = Field(None, ge=0.0, le=1.0)
    hybrid_alpha: float | None = Field(None, ge=0.0, le=1.0)

    @field_validator("known_as_of")
    @classmethod
    def _check_known_as_of(cls, value: datetime | None) -> datetime | None:
        """Validate ``known_as_of`` via the shared knowledge-time rule.

        Args:
            value: Supplied knowledge-time instant, or None.

        Returns:
            The validated instant (see ``_validate_known_as_of`` for the
            rule). Raises ``ValueError`` on naive/future instants, which
            Pydantic surfaces as a 422.
        """
        return _validate_known_as_of(value)


class EvidenceSource(BaseModel):
    """One retrieved chunk sealed into an evidence pack.

    ``excerpt`` is the full chunk text (not truncated like /ask
    citations); ``chunk_sha256`` fingerprints exactly that text and
    ``content_hash``/``status`` are copied from the source
    ``DocumentVersion`` row at pack time.
    """

    chunk_id: int
    document_id: int
    document_title: str
    version_id: int
    version_no: int
    status: str
    section: str | None
    page: int | None
    valid_from: date
    valid_to: date | None
    content_hash: str
    chunk_sha256: str
    excerpt: str
    score: float


class EvidencePack(BaseModel):
    """Sealed evidence envelope returned by ``POST /evidence``.

    ``as_of`` is the *effective* valid-time date (today when omitted)
    and ``known_as_of`` echoes the knowledge-time bound (None = current
    belief). ``pack_sha256`` is the canonical hash defined in the
    evidence route module; ``generated_at`` is deliberately outside
    the sealed payload.
    """

    question: str
    as_of: date
    known_as_of: datetime | None
    generated_at: datetime
    sources: list[EvidenceSource]
    pack_sha256: str


# Diff schemas
class DiffRequest(BaseModel):
    """Payload for ``POST /diff``: two versions of one document, by number or date.

    The route resolves the selection to version rows within the
    caller's tenant (404 when either side cannot be resolved); the GET
    form takes the same parameters as query parameters. Exactly one
    complete pair must be supplied: ``from_version``/``to_version``
    (version numbers) or ``as_of_a``/``as_of_b`` (valid-time dates,
    resolved to the version in force on each date). Omitting
    ``known_as_of`` preserves the legacy resolution; supplying it
    additionally requires both versions to have been believed at that
    instant (see ADR-0003).
    """

    document_id: int = Field(..., ge=1, le=I64_MAX)
    from_version: int | None = Field(None, ge=1, le=2_147_483_647)
    to_version: int | None = Field(None, ge=1, le=2_147_483_647)
    as_of_a: date | None = Field(None, description="Valid-time date resolving the 'from' version")
    as_of_b: date | None = Field(None, description="Valid-time date resolving the 'to' version")
    known_as_of: datetime | None = Field(
        None, description="Knowledge-time instant (UTC): what the system believed then"
    )

    @model_validator(mode="after")
    def _check_selection(self) -> DiffRequest:
        """Require exactly one complete selection pair (numbers or dates).

        Returns:
            ``self`` unchanged when exactly one pair is complete.

        Raises:
            ValueError: When both pairs are complete ("provide either
                version numbers or as_of dates, not both"), exactly one
                side of a pair is supplied ("from_version and
                to_version must be provided together" / "as_of_a and
                as_of_b must be provided together"), or neither pair is
                supplied ("provide from_version/to_version or
                as_of_a/as_of_b"). Each message is reachable: the
                both-complete and half-pair checks run before the
                neither-pair check, which fires only when no pair was
                started. Pydantic surfaces this as a 422.
        """
        if (
            self.from_version is not None
            and self.to_version is not None
            and self.as_of_a is not None
            and self.as_of_b is not None
        ):
            raise ValueError("provide either version numbers or as_of dates, not both")
        if (self.from_version is None) != (self.to_version is None):
            raise ValueError("from_version and to_version must be provided together")
        if (self.as_of_a is None) != (self.as_of_b is None):
            raise ValueError("as_of_a and as_of_b must be provided together")
        if self.from_version is None and self.as_of_a is None:
            raise ValueError("provide from_version/to_version or as_of_a/as_of_b")
        return self

    @field_validator("known_as_of")
    @classmethod
    def _check_known_as_of(cls, value: datetime | None) -> datetime | None:
        """Validate ``known_as_of`` via the shared knowledge-time rule.

        Args:
            value: Supplied knowledge-time instant, or None.

        Returns:
            The validated instant (see ``_validate_known_as_of`` for the
            rule). Raises ``ValueError`` on naive/future instants, which
            Pydantic surfaces as a 422.
        """
        return _validate_known_as_of(value)


class ChangeResponse(BaseModel):
    """One aligned change between two versions in a diff response.

    Text fields come in before/after pairs (an absent side means pure
    addition/deletion). The NLI block (``nli_*`` scores/labels,
    directional ``nli_ab``/``nli_ba``) is best-effort: when the NLI
    model is unavailable ``nli_available`` is False and ``nli_status``
    says why, with scores left None rather than fabricated.
    ``is_metadata`` marks non-prose changes, and
    ``text_source``/``low_confidence`` carry the same OCR-provenance
    caveats as search results.
    """

    change_type: str
    section_a: str | None = None
    section_b: str | None = None
    text_a: str | None = None
    text_b: str | None = None
    description: str = ""
    similarity: float | None = None
    nli_ab: str | None = None
    nli_ba: str | None = None
    summary: str | None = None
    excerpt_before: str | None = None
    excerpt_after: str | None = None
    nli_score: float | None = None
    nli_score_ab: float | None = None
    nli_score_ba: float | None = None
    nli_available: bool = True
    nli_status: str = "ok"
    alignment_mode: str = "semantic"
    alignment_method: str | None = None
    alignment_confidence: float | None = None
    change_kind: str | None = None
    is_metadata: bool = False
    text_source: str = "native"
    low_confidence: bool = False


class DiffResponse(BaseModel):
    """Diff envelope: both endpoints, aligned ``changes``, and a summary.

    ``alignment_mode`` records which alignment produced the changes;
    the route defaults it to ``"semantic"`` when a diff has no changes
    at all (there is no first change to borrow the mode from).
    """

    version_a: VersionResponse
    version_b: VersionResponse
    changes: list[ChangeResponse]
    summary: str
    alignment_mode: str = "semantic"


# Timeline schemas
class TimelineVersion(BaseModel):
    """One version row on a document timeline, in version-number order.

    Carries both temporal axes verbatim from the row: the valid-time
    interval ``[valid_from, valid_to)`` (``valid_to=None`` = open-ended)
    and the knowledge-time interval ``[known_from, known_to)``
    (``known_to=None`` = current belief). ``status`` is the row's
    current lifecycle value (e.g. ``vigente``/``substituida``/
    ``revogada``), not a knowledge-time reconstruction -- see ADR-0003.
    ``supersedes_id`` points at the version this one replaces when a
    link has been recorded, else None.
    """

    version_id: int
    version_no: int
    status: str
    valid_from: date
    valid_to: date | None
    known_from: datetime
    known_to: datetime | None
    supersedes_id: int | None
    content_hash: str


class TimelineResponse(BaseModel):
    """Document timeline envelope: identity plus its versions by ``version_no``."""

    document_id: int
    title: str
    versions: list[TimelineVersion]


# Contradiction schemas
class ContradictionResponse(BaseModel):
    """A detected contradiction between two chunks, with review state.

    ``status`` follows the contradiction lifecycle (``pendente`` ->
    ``confirmada``/``rejeitada`` -> ``resolvida``); ``nli_*`` fields are
    the directional entailment evidence, nullable when the detector
    ran in a reduced mode (``mode``) or NLI was unavailable
    (``nli_status``). ``signals`` is an opaque detector payload kept
    as-is for client-side rendering.
    """

    id: int
    chunk_a_id: int
    chunk_b_id: int
    nli_score: float
    nli_label: str | None = None
    status: str
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    nli_status: str | None = None
    mode: str | None = None
    nli_score_ab: float | None = None
    nli_score_ba: float | None = None
    as_of: date | None = None
    signals: object = None

    class Config:
        """Allow construction from ORM objects (``model_validate``).

        Required: the list route validates ORM rows directly, and
        without ``from_attributes`` Pydantic v2 refuses ORM instances
        (the single-object GET only worked via FastAPI's implicit
        attribute serialization). Its absence made ``GET
        /contradictions`` 500 whenever any row matched.
        """

        from_attributes = True


class ContradictionUpdate(BaseModel):
    """Payload for ``PATCH /contradictions/{id}`` (editor role or above).

    ``status`` accepts only the lifecycle values enforced by the
    pattern (422 otherwise); whether the *transition* from the current
    status is legal is a separate state-machine check in the route
    (409 when it is not). ``reviewed_by`` is accepted for backwards
    compatibility but IGNORED: attribution always comes from the
    authenticated principal, never from a client-supplied string.
    """

    status: str = Field(..., pattern="^(confirmada|rejeitada|resolvida)$")
    # Column is String(255): bound here so over-length values are a clean
    # 422 instead of a flush-time database error.
    reviewed_by: str | None = Field(default=None, max_length=255)


class ContradictionListResponse(BaseModel):
    """Contradiction page plus ``total`` matching the filters (pre-pagination)."""

    contradictions: list[ContradictionResponse]
    total: int


# Supersedes schemas
class SupersedesCandidate(BaseModel):
    """One *suggested* supersession between two versions of a document.

    Suggestions only: nothing is linked until a human (or a future
    workflow) confirms it. ``similarity`` is the detector score the
    caller thresholded via ``min_similarity``; the validity dates show
    why the older version is a candidate for having been replaced.
    """

    supersedes_id: int
    superseded_by_id: int
    similarity: float
    older_version_no: int
    newer_version_no: int
    older_valid_from: date
    newer_valid_from: date


class SupersedesResponse(BaseModel):
    """Supersedes envelope; ``total`` equals the number of candidates returned."""

    candidates: list[SupersedesCandidate]
    total: int


class HealthResponse(BaseModel):
    """Health payload shape (documentation model; ``/health`` returns a dict)."""

    status: str
    version: str
    database: str

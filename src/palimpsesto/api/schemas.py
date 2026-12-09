"""Pydantic schemas for API request/response models."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


# Document schemas
def _validate_known_as_of(value: datetime | None) -> datetime | None:
    """Reject naive or future knowledge-time values (fail-safe, 422)."""
    if value is None:
        return value
    if value.tzinfo is None:
        raise ValueError("known_as_of must be timezone-aware (UTC)")
    if value > datetime.now(UTC):
        raise ValueError("known_as_of must not be in the future")
    return value


class DocumentCreate(BaseModel):
    """Schema for creating a document."""

    title: str = Field(..., min_length=1, max_length=500)
    source_uri: str | None = None


class DocumentResponse(BaseModel):
    """Schema for document response."""

    id: int
    title: str
    source_uri: str | None
    created_at: datetime
    updated_at: datetime

    class Config:
        """Pydantic ORM-mode config."""
        from_attributes = True


# Version schemas
class VersionCreate(BaseModel):
    """Schema for creating a document version."""

    version_no: int = Field(..., ge=1)
    valid_from: date
    valid_to: date | None = None
    file_path: str = Field(..., description="Path to the document file")


class VersionResponse(BaseModel):
    """Schema for version response."""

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
        """Pydantic ORM-mode config."""
        from_attributes = True


# Search schemas
class SearchRequest(BaseModel):
    """Schema for search request."""

    query: str = Field(..., min_length=1)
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
        """Reject naive/future knowledge-time values."""
        return _validate_known_as_of(value)


class SearchResultResponse(BaseModel):
    """Schema for search result."""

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
    """Schema for search response."""

    query: str
    as_of: date
    results: list[SearchResultResponse]
    total: int


# Ask schemas
class AskRequest(BaseModel):
    """Schema for ask request."""

    question: str = Field(..., min_length=1)
    as_of: date | None = Field(None, description="Date for temporal filtering")
    confidence_threshold: float | None = Field(None, ge=0.0, le=1.0)
    known_as_of: datetime | None = Field(
        None, description="Knowledge-time instant (UTC): what the system believed then"
    )

    @field_validator("known_as_of")
    @classmethod
    def _check_known_as_of(cls, value: datetime | None) -> datetime | None:
        """Reject naive/future knowledge-time values."""
        return _validate_known_as_of(value)


class SourceResponse(BaseModel):
    """Schema for source in ask response."""

    document: str
    version: int
    section: str | None
    page: int | None
    valid_from: date
    valid_to: date | None
    excerpt: str


class WarningResponse(BaseModel):
    """Schema for warning in ask response."""

    type: str
    message: str
    contradiction_id: int | None = None


class AskResponse(BaseModel):
    """Schema for ask response."""

    answer: str
    as_of: date | None
    confidence: str = Field(..., pattern="^(high|low|no_evidence)$")
    sources: list[SourceResponse]
    warnings: list[WarningResponse]
    metadata: dict[str, Any] = Field(default_factory=dict)


# Diff schemas
class DiffRequest(BaseModel):
    """Schema for diff request."""

    document_id: int
    from_version: int
    to_version: int


class ChangeResponse(BaseModel):
    """Schema for change in diff response."""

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
    """Schema for diff response."""

    version_a: VersionResponse
    version_b: VersionResponse
    changes: list[ChangeResponse]
    summary: str
    alignment_mode: str = "semantic"


# Contradiction schemas
class ContradictionResponse(BaseModel):
    """Schema for contradiction response."""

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


class ContradictionUpdate(BaseModel):
    """Schema for updating contradiction status."""

    status: str = Field(..., pattern="^(confirmada|rejeitada|resolvida)$")
    reviewed_by: str | None = None


class ContradictionListResponse(BaseModel):
    """Schema for contradiction list response."""

    contradictions: list[ContradictionResponse]
    total: int


# Supersedes schemas
class SupersedesCandidate(BaseModel):
    """Schema for supersedes candidate."""

    supersedes_id: int
    superseded_by_id: int
    similarity: float
    older_version_no: int
    newer_version_no: int
    older_valid_from: date
    newer_valid_from: date


class SupersedesResponse(BaseModel):
    """Schema for supersedes response."""

    candidates: list[SupersedesCandidate]
    total: int


# Health schemas
class HealthResponse(BaseModel):
    """Schema for health response."""

    status: str
    version: str
    database: str

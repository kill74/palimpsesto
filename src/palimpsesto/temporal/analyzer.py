"""Temporal operations including diff and supersedes detection."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.config import settings
from palimpsesto.db.models import Chunk, DocumentVersion

logger = logging.getLogger(__name__)


@dataclass
class DiffResult:
    """Result of comparing two document versions."""

    version_a: DocumentVersion
    version_b: DocumentVersion
    changes: list[Change] = field(default_factory=list)
    summary: str = ""


@dataclass
class Change:
    """A single change between versions."""

    change_type: (
        str  # inalterada|adicionada|removida|alterada_no_significado|reformulada_mesmo_significado
    )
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
    alignment_method: str | None = None  # embedding | lexical | structural
    alignment_confidence: float | None = None
    change_kind: str | None = None  # identical | cosmetic | modified | semantic_risk | added | removed
    is_metadata: bool = False
    text_source: str = "native"
    low_confidence: bool = False


class TemporalError(Exception):
    """Error during temporal operations."""


class TemporalAnalyzer:
    """Analyzer for temporal operations (diff, supersedes)."""

    def __init__(self, session: AsyncSession, nli: object | None = None) -> None:
        """Store session + NLI backend for change classification."""
        self.session = session
        # NLI classifier (reusable NLIClassifier); lazily built if not provided.
        self._nli = nli

    @property
    def nli(self) -> object:
        """Lazily build a shared NLIClassifier."""
        if self._nli is None:
            from palimpsesto.llm.nli import build_nli_classifier

            self._nli = build_nli_classifier(backend=settings.nli_backend, model=settings.nli_model)
        return self._nli

    async def diff_versions(
        self,
        version_id_a: int,
        version_id_b: int,
    ) -> DiffResult:
        """Compare two document versions.

        Args:
            version_id_a: ID of the first version.
            version_id_b: ID of the second version.

        Returns:
            DiffResult with changes between versions.

        Raises:
            TemporalError: If versions not found or comparison fails.
        """
        try:
            # Get versions
            version_a = await self._get_version(version_id_a)
            version_b = await self._get_version(version_id_b)

            # Get chunks for each version
            chunks_a = await self._get_chunks(version_id_a)
            chunks_b = await self._get_chunks(version_id_b)

            # Fase 2: align sections + classify + summarize semantic diff.
            changes = await self._diff_sections(chunks_a, chunks_b)

            # Generate summary
            summary = self._generate_summary(changes, version_a, version_b)

            return DiffResult(
                version_a=version_a,
                version_b=version_b,
                changes=changes,
                summary=summary,
            )

        except Exception as e:
            logger.exception("Diff failed")
            raise TemporalError(f"Diff failed: {e}") from e

    async def find_supersedes_candidates(
        self,
        document_id: int,
        min_similarity: float = 0.5,
    ) -> list[dict[str, Any]]:
        """Find potential supersedes relationships for a document.

        Args:
            document_id: Document ID to analyze.
            min_similarity: Minimum similarity score for candidates.

        Returns:
            list[dict[str, Any]]: Candidate dicts (version ids + similarity); empty if none.

        Raises:
            TemporalError: If retrieving versions or comparing fails.
        """
        try:
            # Get all versions of the document
            versions = await self._get_document_versions(document_id)

            candidates = []

            # Compare each pair of versions
            for i, va in enumerate(versions):
                for vb in versions[i + 1 :]:
                    # Check temporal ordering
                    if va.valid_from < vb.valid_from:
                        older, newer = va, vb
                    else:
                        older, newer = vb, va

                    # Skip if already superseded
                    if newer.supersedes_id == older.id:
                        continue

                    # Calculate similarity between contents
                    chunks_a = await self._get_chunks(older.id)
                    chunks_b = await self._get_chunks(newer.id)

                    similarity = self._calculate_similarity(chunks_a, chunks_b)

                    if similarity >= min_similarity:
                        candidates.append(
                            {
                                "supersedes_id": older.id,
                                "superseded_by_id": newer.id,
                                "similarity": similarity,
                                "older_version_no": older.version_no,
                                "newer_version_no": newer.version_no,
                                "older_valid_from": older.valid_from,
                                "newer_valid_from": newer.valid_from,
                            }
                        )

            return candidates

        except Exception as e:
            logger.exception("Supersedes detection failed")
            raise TemporalError(f"Supersedes detection failed: {e}") from e

    async def _get_version(self, version_id: int) -> DocumentVersion:
        """Get a document version by ID."""
        result = await self.session.execute(
            select(DocumentVersion).where(DocumentVersion.id == version_id)
        )
        version = result.scalar_one_or_none()
        if not version:
            raise TemporalError(f"Version not found: {version_id}")
        return version

    async def _get_chunks(self, version_id: int) -> list[Chunk]:
        """Get all chunks for a version."""
        result = await self.session.execute(
            select(Chunk).where(Chunk.version_id == version_id).order_by(Chunk.position)
        )
        return list(result.scalars().all())

    async def _get_document_versions(self, document_id: int) -> list[DocumentVersion]:
        """Get all versions of a document."""
        result = await self.session.execute(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_no)
        )
        return list(result.scalars().all())

    async def _diff_sections(self, chunks_a: list[Chunk], chunks_b: list[Chunk]) -> list[Change]:
        """Fase 2 semantic diff: reconstruct sections, align, classify, summarize."""
        from palimpsesto.llm.nli import NLIClassifier
        from palimpsesto.temporal.align import (
            align_sections_with_meta,
            content_sections,
            extract_sections,
        )
        from palimpsesto.temporal.classify import ChangeType, classify_change
        from palimpsesto.temporal.summarize import summarize_change

        sections_a = extract_sections(chunks_a)
        sections_b = extract_sections(chunks_b)

        # Metadata sections (title/version) are NOT aligned or counted.
        align_a = content_sections(sections_a)
        align_b = content_sections(sections_b)

        # alignment_mode: semantic if any embeddings to score, else positional.
        has_embeddings = any(s.embedding for s in align_a) or any(s.embedding for s in align_b)
        # Backward-compatible coarse mode; `alignment_method` is the precise one.
        alignment_mode = "semantic" if has_embeddings else "positional"

        alignment = align_sections_with_meta(align_a, align_b)
        matches = alignment.matches

        nli = self.nli
        if not (isinstance(nli, NLIClassifier) or hasattr(nli, "predict")):
            raise TemporalError("nli must be NLIClassifier")

        changes: list[Change] = []
        for match in matches:
            old_text = match.section_a.text if match.section_a else None
            new_text = match.section_b.text if match.section_b else None
            section_a = match.section_a.title if match.section_a else None
            section_b = match.section_b.title if match.section_b else None
            matched_sections = [x for x in (match.section_a, match.section_b) if x is not None]
            confidences = [
                x.ocr_confidence for x in matched_sections if x.ocr_confidence is not None
            ]
            text_source = (
                "ocr" if any(x.text_source == "ocr" for x in matched_sections) else "native"
            )
            low_confidence = bool(confidences) and min(confidences) < settings.ocr_low_confidence

            classification = await classify_change(old_text, new_text, nli=nli)  # type: ignore[arg-type]

            change = Change(
                change_type=classification.change_type.value,
                section_a=section_a,
                section_b=section_b,
                text_a=old_text,
                text_b=new_text,
                similarity=match.similarity,
                excerpt_before=old_text,
                excerpt_after=new_text,
                nli_ab=classification.nli_ab,
                nli_ba=classification.nli_ba,
                nli_score_ab=classification.nli_ab_score,
                nli_score_ba=classification.nli_ba_score,
                nli_score=_max_score(classification.nli_ab_score, classification.nli_ba_score),
                nli_available=classification.nli_available,
                nli_status=classification.nli_status,
                alignment_mode=alignment_mode,
                alignment_method=alignment.method,
                alignment_confidence=alignment.confidence,
                change_kind=classification.change_kind,
                text_source=text_source,
                low_confidence=low_confidence,
                description=_describe(classification.change_type, section_a, section_b),
            )

            if (
                classification.change_type == ChangeType.ALTERADA_NO_SIGNIFICADO
                and old_text
                and new_text
            ):
                summ = await summarize_change(old_text, new_text)
                change.summary = summ.summary
                change.excerpt_before = summ.before
                change.excerpt_after = summ.after

            changes.append(change)

        return changes

    def _compare_sections(
        self,
        chunks_a: list[Chunk],
        chunks_b: list[Chunk],
    ) -> list[Change]:
        """Compare sections between two versions."""
        changes = []

        # Create section maps
        sections_a: dict[str, list[Chunk]] = {}
        for chunk in chunks_a:
            key = chunk.section or f"section_{chunk.position}"
            if key not in sections_a:
                sections_a[key] = []
            sections_a[key].append(chunk)

        sections_b: dict[str, list[Chunk]] = {}
        for chunk in chunks_b:
            key = chunk.section or f"section_{chunk.position}"
            if key not in sections_b:
                sections_b[key] = []
            sections_b[key].append(chunk)

        # Find added sections (in B but not in A)
        for section_key, chunks in sections_b.items():
            if section_key not in sections_a:
                changes.append(
                    Change(
                        change_type="added",
                        section_b=section_key,
                        text_b="\n".join([c.text for c in chunks]),
                        description=f"Section '{section_key}' was added",
                    )
                )

        # Find removed sections (in A but not in B)
        for section_key, chunks in sections_a.items():
            if section_key not in sections_b:
                changes.append(
                    Change(
                        change_type="removed",
                        section_a=section_key,
                        text_a="\n".join([c.text for c in chunks]),
                        description=f"Section '{section_key}' was removed",
                    )
                )

        # Compare common sections
        for section_key in set(sections_a.keys()) & set(sections_b.keys()):
            text_a = "\n".join([c.text for c in sections_a[section_key]])
            text_b = "\n".join([c.text for c in sections_b[section_key]])

            if text_a != text_b:
                # Determine if meaning changed or just reformulation
                if self._meaning_changed(text_a, text_b):
                    changes.append(
                        Change(
                            change_type="modified_meaning",
                            section_a=section_key,
                            section_b=section_key,
                            text_a=text_a,
                            text_b=text_b,
                            description=f"Section '{section_key}' changed in meaning",
                        )
                    )
                else:
                    changes.append(
                        Change(
                            change_type="reformulated",
                            section_a=section_key,
                            section_b=section_key,
                            text_a=text_a,
                            text_b=text_b,
                            description=f"Section '{section_key}' reformulated (same meaning)",
                        )
                    )

        return changes

    def _meaning_changed(self, text_a: str, text_b: str) -> bool:
        """Determine if meaning changed between two texts.

        This is a simplified heuristic. In a full implementation,
        this would use an LLM or more sophisticated NLP.
        """
        # Simple heuristic: check for key differences
        # Remove common words and compare
        words_a = set(text_a.lower().split())
        words_b = set(text_b.lower().split())

        # Calculate Jaccard similarity
        if not words_a or not words_b:
            return True

        intersection = words_a & words_b
        union = words_a | words_b

        similarity = len(intersection) / len(union)

        # If similarity is low, meaning likely changed
        return similarity < 0.5

    def _calculate_similarity(
        self,
        chunks_a: list[Chunk],
        chunks_b: list[Chunk],
    ) -> float:
        """Calculate similarity between two sets of chunks."""
        if not chunks_a or not chunks_b:
            return 0.0

        # Simple text similarity based on word overlap
        text_a = " ".join([c.text for c in chunks_a]).lower()
        text_b = " ".join([c.text for c in chunks_b]).lower()

        words_a = set(text_a.split())
        words_b = set(text_b.split())

        if not words_a or not words_b:
            return 0.0

        intersection = words_a & words_b
        union = words_a | words_b

        return len(intersection) / len(union)

    def _generate_summary(
        self,
        changes: list[Change],
        version_a: DocumentVersion,
        version_b: DocumentVersion,
    ) -> str:
        """Generate a human-readable summary of changes."""
        changes = [c for c in changes if not c.is_metadata]
        if not changes:
            return f"No changes between v{version_a.version_no} and v{version_b.version_no}"

        added = sum(1 for c in changes if c.change_type in ("added", "adicionada"))
        removed = sum(1 for c in changes if c.change_type in ("removed", "removida"))
        modified = sum(
            1 for c in changes if c.change_type in ("modified_meaning", "alterada_no_significado")
        )
        reformulated = sum(
            1 for c in changes if c.change_type in ("reformulated", "reformulada_mesmo_significado")
        )

        parts = []
        if added:
            parts.append(f"{added} section(s) added")
        if removed:
            parts.append(f"{removed} section(s) removed")
        if modified:
            parts.append(f"{modified} section(s) changed in meaning")
        if reformulated:
            parts.append(f"{reformulated} section(s) reformulated")

        summary = f"Changes from v{version_a.version_no} to v{version_b.version_no}: "
        summary += ", ".join(parts)

        return summary


def _describe(change_type: object, section_a: str | None, section_b: str | None) -> str:
    """Human-readable description for a change."""
    section = section_b or section_a or "section"
    value = getattr(change_type, "value", str(change_type))
    labels = {
        "inalterada": f"Section '{section}' unchanged",
        "adicionada": f"Section '{section}' was added",
        "removida": f"Section '{section}' was removed",
        "alterada_no_significado": f"Section '{section}' changed in meaning",
        "reformulada_mesmo_significado": f"Section '{section}' reformulated (same meaning)",
    }
    return labels.get(value, f"Section '{section}' {value}")


def _max_score(a: float | None, b: float | None) -> float | None:
    """Maximum `score` in a result list, or 0.0 if empty."""
    vals = [v for v in (a, b) if v is not None]
    return max(vals) if vals else None

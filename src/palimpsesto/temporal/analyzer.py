"""Temporal operations: version diff and supersedes candidate detection.

Design decisions:

- `diff_versions` runs the Fase-2 pipeline: reconstruct sections from
  stored chunks, drop metadata/header sections, align content sections
  (embedding -> lexical -> structural fallback, see `temporal.align`),
  classify each pair (deterministic signature rules before
  bidirectional NLI, see `temporal.classify`), and summarize only
  meaning-changed sections (`temporal.summarize`). Each `Change`
  carries the alignment method/confidence and bilingual
  (PT-PT canonical) change type, plus OCR provenance
  (`text_source`/`low_confidence`) from the underlying chunks.
- `find_supersedes_candidates` is a *heuristic pre-filter*, not a
  decision: it preloads every version's chunk texts in ONE query
  (texts only — the metric needs no embeddings, avoiding the previous
  O(V^2) refetches) and reports version pairs ordered by `valid_from`
  whose Jaccard word overlap reaches `min_similarity`, skipping pairs
  already linked by `supersedes_id`. Callers must confirm a candidate
  before writing any supersedes link.
- Failures surface as `TemporalError` (wrapping the cause); NLI
  unavailability inside a diff is *not* an exception — classification
  degrades conservatively and records it per change
  (`nli_available`/`nli_status`).

Legacy note: `_compare_sections`/`_meaning_changed`/`_calculate_similarity`
are the pre-Fase-2 implementation, retained unused; the live path is
`_diff_sections`. Their English change-type strings (`added`,
`modified_meaning`, ...) explain why `_generate_summary` accepts both
vocabularies.
"""

from __future__ import annotations

import asyncio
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
    """Result of comparing two versions: entities, per-section changes, summary.

    `changes` follows alignment order (new-document order, then
    removals); `summary` is the one-line human-readable count plus the
    "No changes" sentence when the content sections are identical.
    """

    version_a: DocumentVersion
    version_b: DocumentVersion
    changes: list[Change] = field(default_factory=list)
    summary: str = ""


@dataclass
class Change:
    """A single section change between versions.

    `change_type` is the PT-PT canonical string (see
    `temporal.classify.ChangeType`); the two vocabularies in
    `_generate_summary` exist only for legacy rows. The `nli_*` fields
    mirror the directional classification evidence (`None` labels when
    NLI was unavailable/not consulted — then `nli_available` is False
    and `nli_status` says why); `nli_score` is the max of the two
    directional scores. `alignment_mode` is the coarse legacy flag
    (`semantic` iff any embedding existed, else `positional`), while
    `alignment_method`/`alignment_confidence` give the precise
    fallback-chain outcome. `change_kind` is the
    similarity-independent risk grade; `summary`/`excerpt_before`/
    `excerpt_after` are populated only for meaning-changed sections
    (else excerpts default to the full old/new texts).
    """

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
    change_kind: str | None = (
        None  # identical | cosmetic | modified | semantic_risk | added | removed
    )
    is_metadata: bool = False
    text_source: str = "native"
    low_confidence: bool = False


class TemporalError(Exception):
    """Temporal-operation failure (version lookup, diff, supersedes scan).

    Raised directly for missing versions and invalid NLI backends, and
    wrapping (`from`-chained) around unexpected failures in
    `diff_versions`/`find_supersedes_candidates`, so callers can catch
    one exception type for the whole module.
    """


class TemporalAnalyzer:
    """Diff and supersedes-candidate analysis over one async session.

    Holds no per-call state beyond the session and the (lazily built,
    then shared) NLI classifier, so one instance may run several diffs.
    The session's tenant scoping applies to every query issued here.
    """

    def __init__(self, session: AsyncSession, nli: object | None = None) -> None:
        """Store the session and (optionally) a ready NLI classifier.

        Args:
            session: Async DB session used for all version/chunk reads.
            nli: Pre-built NLI classifier to reuse; `None` defers to
                the lazy `nli` property (shared `build_nli_classifier`
                from settings).
        """
        self.session = session
        # Reusable NLIClassifier; lazily built on first diff if not provided.
        self._nli = nli

    @property
    def nli(self) -> object:
        """Return the shared NLI classifier, building it on first use.

        Returns:
            The injected classifier, or a new one from
            `build_nli_classifier(settings.nli_backend, settings.nli_model)`
            cached for the analyzer's lifetime (model loading is
            expensive; classification itself is per-call stateless).
        """
        if self._nli is None:
            from palimpsesto.llm.nli import build_nli_classifier

            self._nli = build_nli_classifier(backend=settings.nli_backend, model=settings.nli_model)
        return self._nli

    async def diff_versions(
        self,
        version_id_a: int,
        version_id_b: int,
    ) -> DiffResult:
        """Compare two document versions section by section.

        Loads both versions and their chunks, then runs the Fase-2
        pipeline (align -> classify -> summarize meaning changes; see
        `_diff_sections`) and builds the one-line summary. Direction
        matters: `version_id_a` is the old side, `version_id_b` the new
        side (added/removed and NLI directionality follow it).

        Args:
            version_id_a: ID of the old version.
            version_id_b: ID of the new version.

        Returns:
            `DiffResult` with both version rows, the ordered changes,
            and the human-readable summary.

        Raises:
            TemporalError: If either version is missing or any step of
                the comparison fails (cause chained via `from`).
        """
        try:
            version_a = await self._get_version(version_id_a)
            version_b = await self._get_version(version_id_b)
            chunks_a = await self._get_chunks(version_id_a)
            chunks_b = await self._get_chunks(version_id_b)

            # Fase 2: align sections + classify + summarize semantic diff.
            changes = await self._diff_sections(chunks_a, chunks_b)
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
        """Find potential supersedes relationships for a document (heuristic).

        Compares every version pair (ordered by `valid_from`, older
        first) using Jaccard word overlap over preloaded chunk texts,
        and reports pairs at or above `min_similarity` that are not
        already linked (`newer.supersedes_id == older.id`). This is a
        candidate pre-filter only — nothing is written, and a reported
        pair still needs confirmation before any link is recorded.

        Args:
            document_id: Document whose versions are compared.
            min_similarity: Minimum Jaccard similarity (0..1) for a
                pair to be reported; defaults to 0.5.

        Returns:
            Candidate dicts with `supersedes_id` (older),
            `superseded_by_id` (newer), `similarity`, both version
            numbers and both `valid_from` dates; empty if none qualify.

        Raises:
            TemporalError: If retrieving versions/texts or comparing
                fails (cause chained via `from`).
        """
        try:
            versions = await self._get_document_versions(document_id)

            # Preload every version's chunk texts once (texts only: this
            # metric never needs embeddings). Previously each pair refetched
            # both versions' full Chunk rows: O(V^2) queries and payloads.
            texts_by_version = await self._get_chunk_texts_by_version(
                [v.id for v in versions if v.id is not None]
            )

            # Word sets built ONCE per version (previously rebuilt and
            # re-tokenized for both sides of every pair: O(V^2) tokenization).
            word_sets = {
                vid: set(" ".join(texts).lower().split()) for vid, texts in texts_by_version.items()
            }

            candidates = []

            # Every unordered pair once; direction comes from
            # (valid_from, version_no) so equal-valid_from pairs still
            # resolve older->newer by version order, never inverted.
            for i, va in enumerate(versions):
                for vb in versions[i + 1 :]:
                    if (va.valid_from, va.version_no) < (vb.valid_from, vb.version_no):
                        older, newer = va, vb
                    else:
                        older, newer = vb, va

                    # Already-linked pairs are not candidates again.
                    if newer.supersedes_id == older.id:
                        continue

                    words_a = word_sets.get(older.id or -1, set())
                    words_b = word_sets.get(newer.id or -1, set())
                    # |union| = |a| + |b| - |intersection| (no second set).
                    inter = len(words_a & words_b)
                    similarity = (
                        inter / (len(words_a) + len(words_b) - inter)
                        if words_a and words_b
                        else 0.0
                    )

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
        """Fetch one version row by primary key.

        Args:
            version_id: Primary key of the version to fetch.

        Returns:
            The version row.

        Raises:
            TemporalError: If no version has this ID.
        """
        result = await self.session.execute(
            select(DocumentVersion).where(DocumentVersion.id == version_id)
        )
        version = result.scalar_one_or_none()
        if not version:
            raise TemporalError(f"Version not found: {version_id}")
        return version

    async def _get_chunks(self, version_id: int) -> list[Chunk]:
        """Fetch all chunks of a version in `position` order (full rows)."""
        result = await self.session.execute(
            select(Chunk).where(Chunk.version_id == version_id).order_by(Chunk.position)
        )
        return list(result.scalars().all())

    async def _get_document_versions(self, document_id: int) -> list[DocumentVersion]:
        """Fetch all versions of a document ordered by `version_no`."""
        result = await self.session.execute(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_no)
        )
        return list(result.scalars().all())

    async def _diff_sections(self, chunks_a: list[Chunk], chunks_b: list[Chunk]) -> list[Change]:
        """Run the Fase-2 semantic diff over two versions' chunks.

        Reconstructs sections, removes metadata sections from
        alignment/counts entirely, aligns the rest, then classifies
        each match. Per change it propagates OCR provenance
        (`text_source` is `"ocr"` if either side is OCR;
        `low_confidence` when the weakest member chunk is below
        `settings.ocr_low_confidence`). Only
        `alterada_no_significado` pairs with both texts present are
        summarized (`temporal.summarize`), which also replaces the
        excerpts with the summarizer's grounded excerpts.

        Args:
            chunks_a: Old version's chunks.
            chunks_b: New version's chunks.

        Returns:
            One `Change` per alignment match, in alignment order.

        Raises:
            TemporalError: If the configured NLI backend is neither an
                `NLIClassifier` nor exposes `predict`.
        """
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

        # Alignment is synchronous CPU work (O(A*B) scoring + Hungarian);
        # run it in a worker thread so a large diff never stalls the loop.
        alignment = await asyncio.to_thread(align_sections_with_meta, align_a, align_b)
        matches = alignment.matches

        nli = self.nli
        if not (isinstance(nli, NLIClassifier) or hasattr(nli, "predict")):
            raise TemporalError("nli must be NLIClassifier")

        # Sections are independent: classify with bounded concurrency
        # instead of a sequential sum of per-section NLI round-trips.
        # `gather` preserves alignment order in the assembled changes.
        semaphore = asyncio.Semaphore(8)

        async def _classify_one(match: Any) -> Any:
            """Classify one aligned pair under the concurrency cap."""
            old_text = match.section_a.text if match.section_a else None
            new_text = match.section_b.text if match.section_b else None
            async with semaphore:
                classification = await classify_change(old_text, new_text, nli=nli)  # type: ignore[arg-type]
            return match, old_text, new_text, classification

        classified = await asyncio.gather(*[_classify_one(m) for m in matches])

        changes: list[Change] = []
        to_summarize: list[tuple[Change, str, str]] = []
        for match, old_text, new_text, classification in classified:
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
                to_summarize.append((change, old_text, new_text))

            changes.append(change)

        # Summaries are independent LLM calls: bounded-concurrent gather
        # (order preserved by position in `to_summarize`).
        if to_summarize:
            summary_semaphore = asyncio.Semaphore(4)

            async def _summarize_one(
                entry: tuple[Change, str, str],
            ) -> tuple[Change, Any]:
                """Summarize one meaning-changed pair under the cap."""
                change_obj, old_t, new_t = entry
                async with summary_semaphore:
                    summ = await summarize_change(old_t, new_t)
                return change_obj, summ

            for change_obj, summ in await asyncio.gather(
                *[_summarize_one(entry) for entry in to_summarize]
            ):
                change_obj.summary = summ.summary
                change_obj.excerpt_before = summ.before
                change_obj.excerpt_after = summ.after

        return changes

    def _compare_sections(
        self,
        chunks_a: list[Chunk],
        chunks_b: list[Chunk],
    ) -> list[Change]:
        """Legacy pre-Fase-2 section comparison (unused; see module docstring).

        Matches sections by exact name and labels differences with the
        old English vocabulary (`added`/`removed`/`modified_meaning`/
        `reformulated`) via the `_meaning_changed` Jaccard heuristic.
        Retained for reference/back-compat of `_generate_summary`'s
        dual-vocabulary counting; the live diff path is
        `_diff_sections`.
        """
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
        """Legacy heuristic: True iff token-Jaccard overlap is below 0.5.

        Only used by the dead `_compare_sections` path. Texts with no
        tokens on either side count as changed. The live classifier
        (signature rules + bidirectional NLI) supersedes this.
        """
        # Simple heuristic: check for key differences
        # Remove common words and compare
        words_a = set(text_a.lower().split())
        words_b = set(text_b.lower().split())

        # Calculate Jaccard similarity
        if not words_a or not words_b:
            return True

        intersection = len(words_a & words_b)

        similarity = intersection / (len(words_a) + len(words_b) - intersection)

        # If similarity is low, meaning likely changed
        return similarity < 0.5

    async def _get_chunk_texts_by_version(self, version_ids: list[int]) -> dict[int, list[str]]:
        """Load chunk texts for many versions in ONE query (texts only).

        Args:
            version_ids: Version IDs to load; empty returns `{}` without
                querying.

        Returns:
            Mapping version ID -> chunk texts in `position` order
            (versions without chunks map to an empty list). No
            embedding payload is fetched — the supersedes Jaccard
            metric never needs it.
        """
        if not version_ids:
            return {}
        result = await self.session.execute(
            select(Chunk.version_id, Chunk.text)
            .where(Chunk.version_id.in_(version_ids))
            .order_by(Chunk.version_id, Chunk.position)
        )
        texts: dict[int, list[str]] = {vid: [] for vid in version_ids}
        for version_id, text in result.all():
            texts.setdefault(int(version_id), []).append(str(text))
        return texts

    @staticmethod
    def _similarity_from_texts(texts_a: list[str], texts_b: list[str]) -> float:
        """Jaccard word-overlap similarity between two chunk-text sets.

        Args:
            texts_a: Old/lower side chunk texts.
            texts_b: New/higher side chunk texts.

        Returns:
            |words ∩| / |words ∪| over lowercased whitespace tokens of
            the concatenated texts; 0.0 when either side is empty or
            tokenless (so empty versions never qualify as supersedes
            candidates at any positive threshold).
        """
        if not texts_a or not texts_b:
            return 0.0
        words_a = set(" ".join(texts_a).lower().split())
        words_b = set(" ".join(texts_b).lower().split())
        if not words_a or not words_b:
            return 0.0
        inter = len(words_a & words_b)
        return inter / (len(words_a) + len(words_b) - inter)

    def _calculate_similarity(
        self,
        chunks_a: list[Chunk],
        chunks_b: list[Chunk],
    ) -> float:
        """Legacy wrapper: Jaccard similarity between two chunk sets' texts.

        Unused (superseded by the `_similarity_from_texts` preload in
        `find_supersedes_candidates`); kept delegating so semantics
        stay identical.
        """
        return self._similarity_from_texts([c.text for c in chunks_a], [c.text for c in chunks_b])

    def _generate_summary(
        self,
        changes: list[Change],
        version_a: DocumentVersion,
        version_b: DocumentVersion,
    ) -> str:
        """Build the one-line human-readable diff summary.

        Args:
            changes: Classified changes (metadata changes excluded —
                a no-op on the live path, which never emits them).
            version_a: Old version (for the `vN -> vM` label).
            version_b: New version.

        Returns:
            `"No changes between vA and vB"` when nothing remains, else
            `"Changes from vA to vB: ..."` counting added/removed/
            meaning-changed/reformulated. Both the PT-PT canonical and
            legacy English change-type strings are counted.
        """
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

        if not parts:
            # All changes are inalterada (or otherwise uncounted): never
            # return the blank "Changes from vA to vB: " form.
            return f"No changes between v{version_a.version_no} and v{version_b.version_no}"

        summary = f"Changes from v{version_a.version_no} to v{version_b.version_no}: "
        summary += ", ".join(parts)

        return summary


def _describe(change_type: object, section_a: str | None, section_b: str | None) -> str:
    """Human-readable one-line description for a change.

    Args:
        change_type: A `ChangeType` (its `.value` is used) or a bare
            PT-PT string.
        section_a: Old section title, if any.
        section_b: New section title, if any (preferred for display).

    Returns:
        E.g. `"Section 'X' changed in meaning"`; unknown types fall
        back to `"Section 'X' <value>"`, and a missing title displays
        as `section`.
    """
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
    """Maximum of two optional directional NLI scores (`ab`, `ba`).

    Args:
        a: Old->new NLI score, or `None` if unavailable/not run.
        b: New->old NLI score, or `None` likewise.

    Returns:
        The larger present score, or `None` when both are `None`
        (never 0.0 — "no evidence" must stay distinguishable from a
        genuine zero score).
    """
    vals = [v for v in (a, b) if v is not None]
    return max(vals) if vals else None

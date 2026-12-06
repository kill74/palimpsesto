"""Section alignment between two document versions.

Reconstructs document *sections* from stored chunks (grouping by `section`,
ordering by `position`, concatenating text) — chunks larger than the model
limit are rejoined — then pairs sections across versions using optimal
assignment (scipy `linear_sum_assignment`) over cosine similarity of the
embeddings ALREADY STORED on chunks (no recalculation).

Sections already split inside one section (multiple chunks, same `section`)
are rejoined. Sections with `section=None` are treated as individual
sections ordered by `position`.

LIMITATION (documented in docs/limitations.md): assignment is one-to-one
(1<->1). Section splits (1->N) and merges (N->1) are NOT tracked; the
unpaired excess becomes `adicionada`/`removida`. If a section has no stored
embedding, similarity can't be computed; we fall back to purely positional
alignment (no invented embeddings).
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from palimpsesto.db.models import Chunk

logger = logging.getLogger(__name__)

MatchStatus = Literal["aligned", "added", "removed"]

# Small weight for relative-position tie-break (does not dominate similarity).
POSITION_EPSILON = 0.02

# Default minimum cosine similarity to accept a pairing (else added+removed).
DEFAULT_MIN_SIMILARITY = 0.3
# Rename: an aligned pair whose titles differ but whose content is nearly equal.
RENAME_MIN_SIMILARITY = 0.8
# Split/merge: minimum normalized length for a part to be considered.
MIN_PART_CHARS = 20

# Metadata section titles (not counted, not aligned). Configurable patterns.
DEFAULT_METADATA_PATTERNS = [
    r"^\s*vers[ãa]o\s*\d",
    r"^\s*version\s*\d",
    r"^\s*v\d+\s*$",
    r"^\s*documento\s*$",
    r"^\s*autor",
    r"^\s*author",
    r"^\s*data\s*$",
    r"^\s*date\s*$",
    r"^\s*emitido",
    r"^\s*\d{4}-\d{2}-\d{2}\s*$",
]
_MD_HEADING_RE = re.compile(r"^#+\s*")


@dataclass
class Section:
    """A reconstructed document section."""

    title: str | None
    text: str
    index: int
    chunk_ids: list[int] = field(default_factory=list)
    embedding: list[float] | None = None
    page: int | None = None
    is_metadata: bool = False
    section_id: str = ""

    @property
    def key(self) -> str:
        """Sort key for alignment (positional order)."""
        return self.title or f"section_{self.index}"


@dataclass
class SectionMatch:
    """Pairing result between an old section and a new section."""

    section_a: Section | None  # old version
    section_b: Section | None  # new version
    similarity: float | None
    status: MatchStatus
    match_kind: str = "aligned"  # aligned | rename | split | merge
    group_id: str | None = None

    @property
    def title(self) -> str | None:
        """Section title, if any."""
        if self.section_b is not None:
            return self.section_b.title
        if self.section_a is not None:
            return self.section_a.title
        return None


def extract_sections(
    chunks: list[Chunk],
    treat_title_version_as_metadata: bool = True,
    metadata_patterns: list[str] | None = None,
) -> list[Section]:
    """Reconstruct sections from stored chunks.

    Groups by `section`, orders groups by min `position`, concatenates text,
    computes section embedding = mean of chunk embeddings (NULLs skipped).
    """
    ordered = sorted(chunks, key=lambda c: c.position)

    groups: dict[str, list[Chunk]] = {}
    order_keys: list[str] = []
    for chunk in ordered:
        key = chunk.section or f"section_{chunk.position}"
        if key not in groups:
            groups[key] = []
            order_keys.append(key)
        groups[key].append(chunk)

    sections: list[Section] = []
    for index, key in enumerate(order_keys):
        group = groups[key]
        title = group[0].section or None
        text = "\n".join(c.text for c in group).strip()
        embedding = _mean_embedding([c.embedding for c in group])
        page = next((c.page for c in group if c.page is not None), None)
        is_metadata = treat_title_version_as_metadata and _is_metadata_section(
            title, text, metadata_patterns
        )
        sections.append(
            Section(
                title=title,
                text=text,
                index=index,
                chunk_ids=[c.id for c in group],
                embedding=embedding,
                page=page,
                is_metadata=is_metadata,
                section_id=key,
            )
        )
    return sections


def _is_metadata_section(title: str | None, text: str, patterns: list[str] | None) -> bool:
    """Heuristic: title/version/metadata header (not content)."""
    pats = patterns if patterns is not None else DEFAULT_METADATA_PATTERNS
    name = (title or "").strip()
    body = text.strip()
    # bare heading with no content (e.g. '# Title', '## Versão 1 - 2023')
    if _MD_HEADING_RE.match(name):
        name = _MD_HEADING_RE.sub("", name).strip()
    if not body or body == name:
        for pat in pats:
            if re.match(pat, name, re.IGNORECASE):
                return True
    return any(re.match(pat, name, re.IGNORECASE) for pat in pats)


def _normalize_text(text: str) -> str:
    """NFC-normalize and collapse whitespace (comparison-stable text)."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def _annotate_nm(matches: list[SectionMatch]) -> list[SectionMatch]:
    """Annotate rename / split / merge on top of the 1<->1 assignment.

    Split (1 old -> N new): an unpaired *new* section contained in an aligned
    old section is marked `split` (status stays `added`). Merge (N old -> 1
    new) is the symmetric case (status stays `removed`). Rename: an aligned
    pair with different titles but near-identical content.
    """
    aligned = [m for m in matches if m.status == "aligned" and m.section_a and m.section_b]
    for match in aligned:
        title_a = _normalize_text(match.section_a.title or "") if match.section_a else ""
        title_b = _normalize_text(match.section_b.title or "") if match.section_b else ""
        same = title_a.lower() == title_b.lower()
        if title_a and title_b and not same and match.similarity is not None and match.similarity >= RENAME_MIN_SIMILARITY:
            match.match_kind = "rename"
    for match in matches:
        if match.match_kind in ("split", "merge"):
            continue
        if match.status == "added" and match.section_b:
            part = _normalize_text(match.section_b.text)
            if len(part) < MIN_PART_CHARS:
                continue
            for other in aligned:
                if other.section_a and part in _normalize_text(other.section_a.text):
                    match.match_kind = "split"
                    match.group_id = f"{other.section_a.section_id or other.section_a.key}->{other.section_b.section_id if other.section_b else '?'}"
                    break
        elif match.status == "removed" and match.section_a:
            part = _normalize_text(match.section_a.text)
            if len(part) < MIN_PART_CHARS:
                continue
            for other in aligned:
                if other.section_b and part in _normalize_text(other.section_b.text):
                    match.match_kind = "merge"
                    match.group_id = f"{other.section_a.section_id if other.section_a else '?'}->{other.section_b.section_id or other.section_b.key}"
                    break
    return matches


def content_sections(sections: list[Section]) -> list[Section]:
    """Only non-metadata sections (for alignment + summary)."""
    return [s for s in sections if not s.is_metadata]


def _mean_embedding(vectors: list[list[float] | None]) -> list[float] | None:
    """Mean of non-null embedding vectors; None if none present / empty."""
    present = [v for v in vectors if v]
    if not present:
        return None
    dim = len(present[0])
    sums = [0.0] * dim
    count = 0
    for vec in present:
        if len(vec) != dim:
            continue
        for i, x in enumerate(vec):
            sums[i] += x
        count += 1
    if count == 0:
        return None
    return [s / count for s in sums]


def cosine_similarity(a: list[float], b: list[float]) -> float | None:
    """Cosine similarity in [-1,1]; None if shapes mismatch or zero-norm."""
    if not a or not b or len(a) != len(b):
        return None
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return None
    sim = dot / (norm_a * norm_b)
    return max(-1.0, min(1.0, sim))


def align_sections(
    sections_a: list[Section],
    sections_b: list[Section],
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
) -> list[SectionMatch]:
    """Align sections between versions with optimal one-to-one assignment.

    Uses stored embeddings (cosine) + relative-position tie-break. Pairs
    below `min_similarity` are rejected. Unpaired old -> `removed`; unpaired
    new -> `added`. If no embeddings are available at all, falls back to
    purely positional matching.
    """
    if not sections_a and not sections_b:
        return []

    has_embeddings = any(s.embedding for s in sections_a) or any(s.embedding for s in sections_b)

    if not has_embeddings:
        return _align_positional(sections_a, sections_b)

    # Build cost matrix (1 - similarity) for embedding pairs.
    n_a = len(sections_a)
    n_b = len(sections_b)

    # We build a square-ish cost; pairs lacking embeddings get high cost
    # but keep positional tie-break so they can still pair positionally.
    import numpy as np

    big = 2.0  # cost higher than any valid similarity (sim in [-1,1] -> cost [0,2])
    cost = np.full((n_a, n_b), big, dtype=float)

    sim_matrix: list[list[float | None]] = []
    na = max(n_a, 1)
    nb = max(n_b, 1)
    for i, sa in enumerate(sections_a):
        row: list[float | None] = []
        for j, sb in enumerate(sections_b):
            sim: float | None = None
            if sa.embedding and sb.embedding:
                sim = cosine_similarity(sa.embedding, sb.embedding)
            row.append(sim)

            base = (1.0 - sim) if sim is not None else big
            # positional tie-break: closeness in relative order.
            pos_dist = abs(sa.index / na - sb.index / nb)
            cost[i, j] = base + POSITION_EPSILON * pos_dist
        sim_matrix.append(row)

    from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]

    row_idx, col_idx = linear_sum_assignment(cost)

    matched_a: set[int] = set()
    matched_b: set[int] = set()
    matches: list[SectionMatch] = []

    for i, j in zip(row_idx, col_idx, strict=False):
        sim = sim_matrix[i][j]
        # Reject low similarity pairs (can't accept if no embedding + over positional big).
        has_both = bool(sections_a[i].embedding) and bool(sections_b[j].embedding)
        accept = False
        if has_both and sim is not None and sim >= min_similarity:
            accept = True
        elif not has_both:
            # No embeddings to score: accept the optimizer's positional pairing.
            # Its cost is `big + POSITION_EPSILON * pos_dist`, i.e. never `< big`.
            accept = cost[i, j] < big + POSITION_EPSILON
        if accept:
            matches.append(
                SectionMatch(
                    section_a=sections_a[i],
                    section_b=sections_b[j],
                    similarity=sim,
                    status="aligned",
                )
            )
            matched_a.add(i)
            matched_b.add(j)

    # Unmatched old -> removed; unmatched new -> added.
    for i, sa in enumerate(sections_a):
        if i not in matched_a:
            matches.append(
                SectionMatch(section_a=sa, section_b=None, similarity=None, status="removed")
            )
    for j, sb in enumerate(sections_b):
        if j not in matched_b:
            matches.append(
                SectionMatch(section_a=None, section_b=sb, similarity=None, status="added")
            )

    _annotate_nm(matches)

    # Stable ordering by new-version order then old.
    matches.sort(
        key=lambda m: (
            m.section_b.index if m.section_b else (m.section_a.index if m.section_a else 0)
        )
    )
    return matches


def _align_positional(
    sections_a: list[Section],
    sections_b: list[Section],
) -> list[SectionMatch]:
    """Purely positional 1<->1 matching (no embeddings available)."""
    matches: list[SectionMatch] = []
    n = min(len(sections_a), len(sections_b))
    for i in range(n):
        matches.append(
            SectionMatch(
                section_a=sections_a[i], section_b=sections_b[i], similarity=None, status="aligned"
            )
        )
    for i in range(n, len(sections_a)):
        matches.append(
            SectionMatch(section_a=sections_a[i], section_b=None, similarity=None, status="removed")
        )
    for j in range(n, len(sections_b)):
        matches.append(
            SectionMatch(section_a=None, section_b=sections_b[j], similarity=None, status="added")
        )
    return matches


__all__ = [
    "DEFAULT_MIN_SIMILARITY",
    "MatchStatus",
    "Section",
    "SectionMatch",
    "align_sections",
    "cosine_similarity",
    "extract_sections",
]

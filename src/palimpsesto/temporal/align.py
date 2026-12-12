"""Section alignment between two document versions.

Pipeline and key design decisions:

- Sections are *reconstructed* from stored chunks (`extract_sections`):
  chunks sharing a `section` name are rejoined (undoing the chunker's
  splits) and ordered by `position`; a chunk with `section=None` becomes
  its own section. A section's embedding is the mean of its chunks'
  stored embeddings (NULLs skipped) — embeddings are never recalculated.
- Pairing across versions is an optimal one-to-one assignment (scipy
  `linear_sum_assignment`) minimizing ``1 - similarity`` plus a small
  relative-position tie-break (`POSITION_EPSILON`), so near-equal scores
  prefer sections in corresponding positions.
- Fallback chain, with confidence honesty: `embedding` (stored vectors)
  -> `lexical` (token-Jaccard over section text; used per pair when
  either side lacks an embedding, and named as the method when no
  embeddings exist at all) -> `structural` (pure relative position,
  only when there are no embeddings AND zero lexical overlap anywhere;
  reported confidence is capped at 0.2). No embeddings are ever invented.
  `AlignmentResult` always carries the method actually used plus a
  confidence, so callers cannot mistake a positional pairing for a
  semantic one.
- Splits/merges: the assignment stays 1<->1 and unpaired excess still
  surfaces as `added`/`removed`, but `_annotate_nm` then labels an
  unpaired section contained in an aligned counterpart as `split` /
  `merge` (via `SectionMatch.match_kind`), and an aligned pair with
  different titles but near-identical content as `rename`.
- Metadata/header sections (version stamps, author/date lines) are
  flagged by `extract_sections` and excluded upstream via
  `content_sections`, so they are neither aligned nor counted as changes.

Failure modes: a pair scoring below `min_similarity` is rejected and
falls back to added+removed; zero-norm or dimension-mismatched
embeddings yield similarity ``None`` (cost treated as worst-case) and
are likewise rejected; with no embeddings and no shared vocabulary the
structural fallback pairs sections purely by order at low confidence.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from palimpsesto.db.models import Chunk

logger = logging.getLogger(__name__)

MatchStatus = Literal["aligned", "added", "removed"]

# Small weight for the relative-position tie-break in the assignment cost:
# large enough to prefer corresponding positions on ties, small enough that
# a genuinely higher similarity always wins.
POSITION_EPSILON = 0.02

# Default minimum similarity (cosine or lexical Jaccard, per pair) needed to
# accept a pairing; below it the pair degrades to added+removed.
DEFAULT_MIN_SIMILARITY = 0.3
# Rename threshold: an aligned pair with different titles but similarity at
# or above this is treated as the same section retitled, not a move.
RENAME_MIN_SIMILARITY = 0.8
# Split/merge annotation: minimum normalized length for the contained part,
# so a stray short string cannot manufacture a split/merge.
MIN_PART_CHARS = 20

# Metadata section-title patterns (PT-PT + EN version/author/date headers).
# Matching sections are flagged `is_metadata` and excluded from alignment.
DEFAULT_METADATA_PATTERNS = [
    r"^\s*vers[ãa]o\s*\d",
    r"^\s*version\s*\d",
    r"^\s*v\d+\s*$",
    r"^\s*documento\s*$",
    r"^\s*autor(?:es)?\b",
    r"^\s*author(?:s)?\b",
    r"^\s*data\s*$",
    r"^\s*date\s*$",
    r"^\s*emitido\b",
    r"^\s*\d{4}-\d{2}-\d{2}\s*$",
]
_MD_HEADING_RE = re.compile(r"^#+\s*")


@dataclass
class Section:
    """A reconstructed document section (one or more rejoined chunks).

    `index` is the 0-based order among sections of the same version;
    `embedding` is the mean of member chunk embeddings (`None` when no
    chunk carries one); `ocr_confidence` is the *minimum* member-chunk
    confidence (weakest link), and `text_source` is `"ocr"` if any chunk
    came from OCR.
    """

    title: str | None
    text: str
    index: int
    chunk_ids: list[int] = field(default_factory=list)
    embedding: list[float] | None = None
    page: int | None = None
    is_metadata: bool = False
    section_id: str = ""
    text_source: str = "native"
    ocr_confidence: float | None = None

    @property
    def key(self) -> str:
        """Human-readable section key: title if present, else `section_<index>`."""
        return self.title or f"section_{self.index}"


@dataclass
class SectionMatch:
    """Pairing of one old section with one new section (or a lone excess).

    `status` is the assignment outcome (`aligned`/`added`/`removed`);
    `match_kind` refines it post-hoc (`aligned`/`rename`/`split`/`merge`,
    see `_annotate_nm`) without changing `status`, and `group_id` links a
    split/merge part to its parent aligned pair.
    """

    section_a: Section | None  # old version
    section_b: Section | None  # new version
    similarity: float | None
    status: MatchStatus
    match_kind: str = "aligned"  # aligned | rename | split | merge
    group_id: str | None = None

    @property
    def title(self) -> str | None:
        """Display title: the new section's title, else the old one's, else `None`."""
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
    """Reconstruct sections from stored chunks of one version.

    Args:
        chunks: Stored chunks of a single version, in any order.
        treat_title_version_as_metadata: When true (default), flag
            header-like sections (version/author/date titles) as
            metadata so callers can exclude them from alignment/counts.
        metadata_patterns: Regexes matched against the section title;
            `None` selects `DEFAULT_METADATA_PATTERNS`.

    Returns:
        Sections ordered by their first chunk's `position`. Chunks
        sharing a `section` name are rejoined into one section (text
        concatenated in position order, embedding averaged); a chunk
        with `section=None` forms its own section. `page` is the first
        non-null chunk page, `ocr_confidence` the minimum member
        confidence, and `text_source` is `"ocr"` if any chunk is OCR.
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
        confidences = [
            float(value)
            for value in (getattr(c, "ocr_confidence", None) for c in group)
            if value is not None
        ]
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
                text_source=(
                    "ocr"
                    if any(getattr(c, "text_source", "native") == "ocr" for c in group)
                    else "native"
                ),
                ocr_confidence=min(confidences) if confidences else None,
            )
        )
    return sections


def _is_metadata_section(title: str | None, text: str, patterns: list[str] | None) -> bool:
    """Heuristic: decide whether a section is a version/metadata header.

    Args:
        title: Section title (`None` for unnamed sections).
        text: Concatenated section text.
        patterns: Title regexes to match; `None` uses the defaults.

    Returns:
        True when the (markdown-prefix-stripped) title matches any
        pattern — e.g. `Versão 3`, `author`, a bare ISO date. A
        content-less body (empty, or equal to the heading itself) is
        additionally checked first, but the final pattern match on the
        title is what decides.
    """
    pats = patterns if patterns is not None else DEFAULT_METADATA_PATTERNS
    name = (title or "").strip()
    body = text.strip()
    # Strip a markdown heading prefix ('# Title', '## Versão 1 - 2023')
    # so the patterns below see the bare heading text.
    if _MD_HEADING_RE.match(name):
        name = _MD_HEADING_RE.sub("", name).strip()
    if not body or body == name:
        for pat in pats:
            if re.match(pat, name, re.IGNORECASE):
                return True
    return any(re.match(pat, name, re.IGNORECASE) for pat in pats)


def _normalize_text(text: str) -> str:
    """NFC-normalize and collapse whitespace for stable textual comparison.

    Args:
        text: Raw section text or title.

    Returns:
        The text with every whitespace run collapsed to one space and
        ends trimmed, so containment/equality checks are insensitive to
        line wrapping and Unicode composition differences.
    """
    # ASCII is NFC-invariant: skip the normalization allocation.
    if text.isascii():
        return re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def _annotate_nm(matches: list[SectionMatch]) -> list[SectionMatch]:
    """Annotate rename / split / merge on top of the strict 1<->1 assignment.

    The assignment itself never pairs 1<->N; this pass only *labels*
    outcomes so downstream classification can distinguish a retitled or
    re-chunked section from a genuinely new/removed one:

    - Rename: an `aligned` pair whose normalized titles both exist and
      differ (case-insensitively) while similarity >=
      `RENAME_MIN_SIMILARITY`.
    - Split (1 old -> N new): an unpaired *new* section whose normalized
      text (>= `MIN_PART_CHARS`) is contained in an aligned old section
      is marked `split`; `status` stays `added` and `group_id` points
      from the parent old section to the parent aligned new section.
    - Merge (N old -> 1 new): the symmetric containment case; `status`
      stays `removed`.

    Only `aligned` pairs can act as split/merge containers, and the
    first matching container wins, so annotation is deterministic.

    Args:
        matches: Fresh assignment results, mutated in place.

    Returns:
        The same list, with `match_kind`/`group_id` filled in.
    """
    aligned = [m for m in matches if m.status == "aligned" and m.section_a and m.section_b]
    # Pre-normalize aligned container texts once: the split/merge scans
    # below compare every part against every container.
    aligned_norm_a = [_normalize_text(m.section_a.text) if m.section_a else "" for m in aligned]
    aligned_norm_b = [_normalize_text(m.section_b.text) if m.section_b else "" for m in aligned]
    for match in aligned:
        title_a = _normalize_text(match.section_a.title or "") if match.section_a else ""
        title_b = _normalize_text(match.section_b.title or "") if match.section_b else ""
        same = title_a.lower() == title_b.lower()
        if (
            title_a
            and title_b
            and not same
            and match.similarity is not None
            and match.similarity >= RENAME_MIN_SIMILARITY
        ):
            match.match_kind = "rename"
    for match in matches:
        if match.match_kind in ("split", "merge"):
            continue
        if match.status == "added" and match.section_b:
            part = _normalize_text(match.section_b.text)
            if len(part) < MIN_PART_CHARS:
                continue
            for other, norm_a in zip(aligned, aligned_norm_a, strict=True):
                if other.section_a and part in norm_a:
                    match.match_kind = "split"
                    match.group_id = f"{other.section_a.section_id or other.section_a.key}->{other.section_b.section_id if other.section_b else '?'}"
                    break
        elif match.status == "removed" and match.section_a:
            part = _normalize_text(match.section_a.text)
            if len(part) < MIN_PART_CHARS:
                continue
            for other, norm_b in zip(aligned, aligned_norm_b, strict=True):
                if other.section_b and part in norm_b:
                    match.match_kind = "merge"
                    match.group_id = f"{other.section_a.section_id if other.section_a else '?'}->{other.section_b.section_id or other.section_b.key}"
                    break
    return matches


def content_sections(sections: list[Section]) -> list[Section]:
    """Return only the non-metadata sections, for alignment and summaries.

    Args:
        sections: Sections of one version, as from `extract_sections`.

    Returns:
        The sections not flagged `is_metadata`, in original order.
        Dropping headers here is what keeps version stamps out of both
        the assignment cost matrix and the change counts.
    """
    return [s for s in sections if not s.is_metadata]


def _mean_embedding(vectors: list[list[float] | None]) -> list[float] | None:
    """Average a section's chunk embeddings into one section vector.

    Args:
        vectors: Member-chunk embeddings, possibly containing `None`s.

    Returns:
        The element-wise mean of the present vectors, or `None` when no
        vector is present. Vectors whose dimension differs from the
        majority dimension among present vectors are skipped rather
        than averaged in, so a stray mismatched embedding cannot
        corrupt the mean.
    """
    # Non-finite members are dropped, not averaged in: one NaN/Inf chunk
    # must not poison a section other chunks could have scored.
    present = [v for v in vectors if v and all(math.isfinite(float(x)) for x in v)]
    if not present:
        return None
    # Majority dimension wins: keying off the first present vector lets a
    # single stray mismatched embedding poison the whole section. Ties
    # keep the earliest-occurring dimension (first present wins).
    dim_counts: dict[int, int] = {}
    for vector in present:
        dim_counts[len(vector)] = dim_counts.get(len(vector), 0) + 1
    dim = len(present[0])
    for candidate, count in dim_counts.items():
        if count > dim_counts[dim]:
            dim = candidate
    rows = [v for v in present if len(v) == dim]
    if not rows:  # pragma: no cover - dim is chosen from present itself
        return None
    import numpy as np

    result: list[float] = np.asarray(rows, dtype=float).mean(axis=0).tolist()
    return result


def cosine_similarity(a: list[float], b: list[float]) -> float | None:
    """Cosine similarity in [-1, 1] between two embedding vectors.

    Args:
        a: First embedding.
        b: Second embedding.

    Returns:
        The clamped cosine similarity, or `None` when it is undefined:
        either vector empty, dimensions mismatched, or a zero norm.
        Callers must treat `None` as "unscorable" (worst-case cost),
        never as 0.0, so missing embeddings cannot masquerade as
        merely-dissimilar ones.
    """
    if not a or not b or len(a) != len(b):
        return None
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return None
    sim = dot / (norm_a * norm_b)
    if not math.isfinite(sim):
        # NaN/Inf must be unscorable (None): the clamp below would turn
        # NaN into a perfect 1.0 (NaN comparisons are all False, so
        # min(1.0, nan) keeps 1.0).
        return None
    return max(-1.0, min(1.0, sim))


@dataclass
class AlignmentResult:
    """Alignment output plus which fallback method was used and its confidence.

    `method` is one of `embedding`/`lexical`/`structural` (see module
    docstring); `confidence` is 0..1 but deliberately *not* comparable
    across methods — a structural result is capped at 0.2 so downstream
    consumers must gate on `method`, not just the numeric confidence.
    """

    matches: list[SectionMatch]
    method: str  # embedding | lexical | structural
    confidence: float


def _lexical_similarity(a: str, b: str) -> float:
    """Token-Jaccard similarity over normalized, lowercased text.

    Args:
        a: First text.
        b: Second text.

    Returns:
        |A ∩ B| / |A ∪ B| over whitespace token sets, or 0.0 when
        either side has no tokens. This is the embedding-free scoring
        used by the `lexical` fallback; it is order-insensitive by
        construction.
    """
    tokens_a = set(_normalize_text(a).lower().split())
    tokens_b = set(_normalize_text(b).lower().split())
    if not tokens_a or not tokens_b:
        return 0.0
    inter = len(tokens_a & tokens_b)
    return inter / (len(tokens_a) + len(tokens_b) - inter)


def _finalize(matches: list[SectionMatch], method: str, confidence: float) -> AlignmentResult:
    """Annotate split/merge/rename, order matches, and wrap the result.

    Args:
        matches: Assignment results (mutated by annotation/sorting).
        method: Fallback method that produced the assignment.
        confidence: Raw confidence; rounded to 4 decimal places here so
            results are stable for equality checks and logging.

    Returns:
        An `AlignmentResult` sorted by new-section index (falling back
        to old-section index for removals), i.e. document order.
    """
    _annotate_nm(matches)
    matches.sort(
        key=lambda m: (
            m.section_b.index if m.section_b else (m.section_a.index if m.section_a else 0)
        )
    )
    return AlignmentResult(matches=matches, method=method, confidence=round(confidence, 4))


def align_sections(
    sections_a: list[Section],
    sections_b: list[Section],
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
) -> list[SectionMatch]:
    """Align sections between versions (backward-compatible wrapper).

    Args:
        sections_a: Old-version (content) sections.
        sections_b: New-version (content) sections.
        min_similarity: Minimum per-pair similarity to accept a pairing.

    Returns:
        Just the matches, discarding method/confidence metadata. Prefer
        `align_sections_with_meta` so callers can honor confidence
        honesty (e.g. not presenting structural pairings as semantic).
    """
    return align_sections_with_meta(sections_a, sections_b, min_similarity).matches


def align_sections_with_meta(
    sections_a: list[Section],
    sections_b: list[Section],
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
) -> AlignmentResult:
    """Align sections with an explicit fallback method and confidence.

    Fallback chain (confidence honesty is the point of this API):
    `embedding` when any stored embedding exists on either side ->
    `lexical` token-Jaccard -> `structural` relative position, used
    only when there are no embeddings and no lexical overlap anywhere.
    Structural-only results report confidence 0.2 and empty input
    reports 0.0, so a positional pairing never presents itself as a
    semantic one.

    Per pair, cosine similarity is used when *both* sections have
    embeddings, otherwise lexical Jaccard. A proposed pair is accepted
    when its similarity reaches `min_similarity`; one exception: when
    embeddings exist somewhere in the inputs but this pair lacks an
    embedding on one side, the Hungarian-chosen pair is accepted as a
    positional fit even below the threshold (its similarity is still
    recorded). Pairs with unscorable similarity (`None`: zero-norm or
    dimension-mismatched vectors) are rejected. Unmatched old/new
    sections become `removed`/`added`, later annotated for split/merge.

    Args:
        sections_a: Old-version content sections (see
            `content_sections`); metadata must already be excluded.
        sections_b: New-version content sections.
        min_similarity: Minimum per-pair score to accept a pairing.

    Returns:
        `AlignmentResult` whose `method` is `embedding` if any
        embedding was present (even if some pairs fell back to lexical),
        else `lexical`, else `structural`; `confidence` is the mean
        similarity of accepted pairs (mixing cosine/Jaccard scales when
        both occur), 0.0 when nothing was accepted, 0.2 for the
        structural fallback, and 0.0 for two empty inputs.
    """
    if not sections_a and not sections_b:
        return AlignmentResult([], "structural", 0.0)

    has_embeddings = any(s.embedding for s in sections_a) or any(s.embedding for s in sections_b)

    # Lexical token sets are computed ONCE per section and reused for every
    # pair (previously both texts were re-tokenized per pair: O(A*B) text
    # processing). They are only needed when some pair must fall back to
    # lexical scoring: when every section carries an embedding, no pair
    # ever looks at tokens (and the lexical-signal probe below is moot),
    # so tokenizing every section was pure waste on the hot path.
    needs_tokens = (
        not has_embeddings
        or any(not s.embedding for s in sections_a)
        or any(not s.embedding for s in sections_b)
    )
    tokens_a = (
        [set(_normalize_text(s.text).lower().split()) for s in sections_a]
        if needs_tokens
        else [set() for _ in sections_a]
    )
    tokens_b = (
        [set(_normalize_text(s.text).lower().split()) for s in sections_b]
        if needs_tokens
        else [set() for _ in sections_b]
    )

    def _jaccard(ta: set[str], tb: set[str]) -> float:
        """Token-Jaccard over precomputed sets (0.0 when either is empty)."""
        if not ta or not tb:
            return 0.0
        inter = len(ta & tb)
        return inter / (len(ta) + len(tb) - inter)

    lexical_signal = (
        False
        if has_embeddings
        else any(_jaccard(ta, tb) > 0.0 for ta in tokens_a for tb in tokens_b)
    )

    if not has_embeddings and not lexical_signal:
        return _finalize(_align_positional(sections_a, sections_b), "structural", 0.2)  # low

    import numpy as np

    n_a, n_b = len(sections_a), len(sections_b)

    # Pre-normalized embedding matrices for one BLAS matmul instead of a
    # pure-Python cosine per pair (measured ~200x at 200x200x1024). Only
    # when every present embedding shares one dimension; mixed dimensions
    # fall back to per-pair cosine_similarity (which returns None on
    # mismatch), and non-finite norms fall back the same way.
    emb_matrix: Any = None
    norms_a: list[float] = []
    norms_b: list[float] = []
    present_dims = {len(s.embedding) for s in (*sections_a, *sections_b) if s.embedding}
    if has_embeddings and len(present_dims) == 1 and sections_a and sections_b:
        try:
            dim = next(iter(present_dims))

            def _normalized(sections: list[Section]) -> tuple[Any, list[float]]:
                """Unit-normalized embedding matrix + per-section norms."""
                mat = np.zeros((len(sections), dim), dtype=float)
                norms: list[float] = []
                for idx, sec in enumerate(sections):
                    if sec.embedding and len(sec.embedding) == dim:
                        vec = np.asarray(sec.embedding, dtype=float)
                        nrm = float(np.linalg.norm(vec))
                        norms.append(nrm)
                        if nrm > 0:
                            mat[idx] = vec / nrm
                    else:
                        norms.append(0.0)
                return mat, norms

            mat_a, norms_a = _normalized(sections_a)
            mat_b, norms_b = _normalized(sections_b)
            candidate_matrix = mat_a @ mat_b.T
            if np.isfinite(candidate_matrix).all() and all(
                np.isfinite(n) for n in (*norms_a, *norms_b)
            ):
                emb_matrix = candidate_matrix
        except Exception:  # noqa: BLE001 - fall back to per-pair cosine below
            emb_matrix = None

    # Worst-case cost sentinel: above any real ``1 - sim + eps`` value
    # (max ~1.02), so unscorable pairs are only ever chosen when the
    # assignment has nothing better — and are then rejected below.
    big = 2.0
    cost = np.full((n_a, n_b), big, dtype=float)
    sim_matrix: list[list[float | None]] = []
    na, nb = max(n_a, 1), max(n_b, 1)
    all_embedded = all(s.embedding for s in sections_a) and all(s.embedding for s in sections_b)
    if emb_matrix is not None and all_embedded and n_a and n_b:
        # Vectorized cost: identical arithmetic to the per-pair loop
        # below (zero-norm pairs unscorable -> worst-case cost + None).
        valid = (np.asarray(norms_a) > 0)[:, None] & (np.asarray(norms_b) > 0)[None, :]
        sims = np.clip(emb_matrix, -1.0, 1.0)
        pos_a = np.array([s.index for s in sections_a], dtype=float) / na
        pos_b = np.array([s.index for s in sections_b], dtype=float) / nb
        cost = np.where(valid, 1.0 - sims, big) + POSITION_EPSILON * np.abs(
            pos_a[:, None] - pos_b[None, :]
        )
        sim_rows: list[list[float | None]] = sims.tolist()
        for i_invalid, j_invalid in np.argwhere(~valid):
            sim_rows[int(i_invalid)][int(j_invalid)] = None
        sim_matrix = sim_rows
    else:
        for i, sa in enumerate(sections_a):
            row: list[float | None] = []
            for j, sb in enumerate(sections_b):
                if has_embeddings and sa.embedding and sb.embedding:
                    if emb_matrix is not None:
                        sim: float | None = (
                            None
                            if norms_a[i] == 0.0 or norms_b[j] == 0.0
                            else max(-1.0, min(1.0, float(emb_matrix[i, j])))
                        )
                    else:
                        sim = cosine_similarity(sa.embedding, sb.embedding)
                else:
                    sim = _jaccard(tokens_a[i], tokens_b[j])
                row.append(sim)
                base = (1.0 - sim) if sim is not None else big
                cost[i, j] = base + POSITION_EPSILON * abs(sa.index / na - sb.index / nb)
            sim_matrix.append(row)

    from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]

    row_idx, col_idx = linear_sum_assignment(cost)
    matched_a: set[int] = set()
    matched_b: set[int] = set()
    matches: list[SectionMatch] = []
    accepted_sims: list[float] = []
    for i, j in zip(row_idx, col_idx, strict=False):
        sim = sim_matrix[i][j]
        has_both = bool(sections_a[i].embedding) and bool(sections_b[j].embedding)
        accept = False
        if sim is not None and sim >= min_similarity:
            accept = True
        elif has_embeddings and not has_both and cost[i, j] < big + POSITION_EPSILON:
            accept = True  # positional fit when one side lacks an embedding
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
            if sim is not None:  # pragma: no branch - accepted implies sim set
                accepted_sims.append(sim)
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

    confidence = sum(accepted_sims) / len(accepted_sims) if accepted_sims else 0.0
    method = "embedding" if has_embeddings else "lexical"
    return _finalize(matches, method, confidence)


def _align_positional(
    sections_a: list[Section],
    sections_b: list[Section],
) -> list[SectionMatch]:
    """Pair sections purely by order (last-resort structural fallback).

    Args:
        sections_a: Old-version content sections.
        sections_b: New-version content sections.

    Returns:
        The first ``min(len_a, len_b)`` pairs matched by index with
        similarity `None`; any excess old/new sections trail as
        `removed`/`added`. Used only when neither embeddings nor any
        lexical overlap exist, so pairing carries no semantic claim.
    """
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
    "AlignmentResult",
    "MatchStatus",
    "Section",
    "SectionMatch",
    "align_sections",
    "align_sections_with_meta",
    "content_sections",
    "cosine_similarity",
    "extract_sections",
]

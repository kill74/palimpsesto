"""Contradiction candidate generation (PALIMPSESTO.md §6 F6, phase 3).

Comparing all pairs is quadratic, so generation bounds the work while
keeping the semantics strict:

- Tenant + validity window: only chunks from versions valid on
  `as_of` (`valid_from <= d < valid_to`, `status != 'revogada'`),
  tenant-scoped through the session's bound tenant
  (`raw_tenant_params`; an unscoped session sees all tenants, which is
  a test-only configuration).
- DIFFERENT-document rule: only cross-document pairs are candidates —
  two versions of one document are revisions, not contradictions,
  however dissimilar their chunks.
- Bounding: top-k per chunk (`top_k_per_chunk`, ranked per lower-index
  chunk), a global similarity-descending order, and a hard
  `max_pairs` cap. `find_candidates` assigns 0-based `rank` after the
  cap. `n_pairs_considered` counts pairs *after* the per-chunk top-k
  (i.e. what the cap/filter actually see), not the raw cross product.

Similarity honesty: pairs that cannot be scored (missing embedding on
either side, dimension mismatch, zero norm) keep `similarity=None`;
they sort as 0.0 and survive the `min_similarity` filter (the filter
applies only where scorable), so an unscored corpus still yields
candidates rather than silence — detection then decides with
text/rules alone. Scoring runs on a thread (`asyncio.to_thread`):
the O(N^2) pass must never block the event loop.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.temporal.align import cosine_similarity

logger = logging.getLogger(__name__)

DEFAULT_CANDIDATE_MIN_SIMILARITY = 0.4
DEFAULT_MAX_PAIRS = 1000
DEFAULT_TOP_K_PER_CHUNK = 10


@dataclass
class CandidateChunk:
    """A chunk from a version valid at `as_of`, with document provenance.

    `embedding` is the stored vector (`None` when absent/unparseable);
    unscored pairs involving such chunks surface downstream as
    `similarity=None`, never as a fabricated 0.0 score.
    """

    chunk_id: int
    version_id: int
    document_id: int
    document_title: str
    version_no: int
    section: str | None
    page: int | None
    text: str
    embedding: list[float] | None = None


@dataclass
class CandidatePair:
    """A cross-document chunk pair with its similarity and final rank.

    `similarity` is `None` when unscorable (see module docstring);
    `rank` is assigned by `find_candidates` after the global sort and
    `max_pairs` cap (0 = most similar returned pair).
    """

    chunk_a: CandidateChunk
    chunk_b: CandidateChunk
    similarity: float | None
    rank: int = 0


@dataclass
class CandidateResult:
    """Output of candidate generation for one `as_of` date.

    `n_chunks` is the valid chunk pool; `n_pairs_considered` the pairs
    surviving the per-chunk top-k; `n_pairs_returned` the pairs after
    the global sort/filter/cap (`len(pairs)`).
    """

    pairs: list[CandidatePair] = field(default_factory=list)
    n_chunks: int = 0
    n_pairs_considered: int = 0
    n_pairs_returned: int = 0
    as_of: date | None = None


def _score_blocked(
    chunks: list[CandidateChunk],
    normalized: Any,
    norms: Any,
    embedded_idx: list[int],
    min_similarity: float,
    top_k_per_chunk: int,
) -> list[CandidatePair]:
    """Blocked-matmul scoring for the uniform-dimension case.

    Semantics are identical to the per-pair python loop in
    `_score_candidates`: cross-document pairs only, unscorable pairs
    (missing/zero-norm embeddings) kept as ``None`` sorting as 0.0,
    scorable pairs below `min_similarity` dropped, per-chunk stable
    order (score desc, chunk index asc) truncated to top-k. The
    similarity matrix is computed in row blocks (one matmul per block
    instead of one matvec per chunk re-reading the whole matrix).
    """
    import numpy as np

    n = len(chunks)
    doc_ids = np.array([c.document_id for c in chunks])
    embedded_arr = np.array(embedded_idx, dtype=int)
    emb_pos = np.full(n, -1, dtype=int)
    emb_pos[embedded_arr] = np.arange(len(embedded_idx))
    norm_by_chunk = np.zeros(n)
    norm_by_chunk[embedded_arr] = norms
    scored: list[CandidatePair] = []
    for start in range(0, n, 256):
        end = min(start + 256, n)
        block = np.zeros((end - start, n))
        rows_emb = emb_pos[start:end]
        valid_rows = rows_emb >= 0
        if valid_rows.any():
            sims = normalized[rows_emb[valid_rows]] @ normalized.T
            np.clip(sims, -1.0, 1.0, out=sims)
            block[np.ix_(np.where(valid_rows)[0], embedded_arr)] = sims
        for bi in range(end - start):
            i = start + bi
            ca = chunks[i]
            eff = block[bi].copy()
            scorable = np.zeros(n, dtype=bool)
            if valid_rows[bi] and norms[rows_emb[bi]] > 0:
                scorable[embedded_arr] = norms > 0
            valid = np.ones(n, dtype=bool)
            valid[: i + 1] = False
            valid &= doc_ids != doc_ids[i]
            excluded = scorable & (eff < min_similarity)
            eff[~scorable] = 0.0
            eff[~valid | excluded] = -np.inf
            cand_idx = np.flatnonzero(np.isfinite(eff))
            k = min(top_k_per_chunk, len(cand_idx))
            if k <= 0:
                continue
            if len(cand_idx) > k:
                vals = eff[cand_idx]
                thr = np.partition(vals, len(vals) - k)[len(vals) - k]
                chosen = np.concatenate(
                    [cand_idx[vals > thr], cand_idx[vals == thr][: k - int((vals > thr).sum())]]
                )
            else:
                chosen = cand_idx
            order = chosen[np.lexsort((chosen, -eff[chosen]))]
            for j in order:
                jj = int(j)
                scored.append(
                    CandidatePair(
                        chunk_a=ca,
                        chunk_b=chunks[jj],
                        similarity=float(eff[jj]) if scorable[jj] else None,
                    )
                )
    return scored


def _score_candidates(
    chunks: list[CandidateChunk],
    min_similarity: float,
    top_k_per_chunk: int,
) -> list[CandidatePair]:
    """Score cross-document pairs and keep the top-k partners per chunk.

    Pairs are enumerated once (`j > i`) from different documents only,
    filtered by `min_similarity` *when scorable*, sorted per chunk by
    similarity descending (`None` sorts as 0.0), and truncated to
    `top_k_per_chunk` partners of the lower-index chunk.

    Scoring path: when every embedded chunk shares one dimension,
    similarities come from a pre-normalized NumPy matrix scored in
    row blocks (one BLAS matmul per block instead of a pure-Python
    three-pass cosine per pair) — and the result is clamped to
    [-1, 1]. Pairs the Python
    `cosine_similarity` would score `None` (missing embedding,
    mismatched dims, zero norm) stay `None` here too; mismatched
    dimensions or unavailable NumPy fall back to the Python loop,
    preserving pair order either way (float sums may differ at ~1e-16).

    Args:
        chunks: Valid chunks across documents (any order preserved).
        min_similarity: Drop scorable pairs below this similarity.
        top_k_per_chunk: Max partners kept per lower-index chunk.

    Returns:
        Scored `CandidatePair`s in per-chunk enumeration order (the
        caller re-sorts globally); unscorable pairs are retained with
        `similarity=None`.

    Raises:
        ValueError: If `top_k_per_chunk` is negative (a negative slice
            would silently drop partners instead of bounding them).
    """
    if top_k_per_chunk < 0:
        raise ValueError("top_k_per_chunk must be >= 0")
    embedded_idx = [i for i, c in enumerate(chunks) if c.embedding]
    dims = {len(chunks[i].embedding or []) for i in embedded_idx}
    normalized: Any = None
    norms: Any = None
    if len(dims) == 1:
        try:
            import numpy as np

            matrix = np.asarray([chunks[i].embedding for i in embedded_idx], dtype=float)
            norms = np.linalg.norm(matrix, axis=1)
            if np.isfinite(norms).all():
                normalized = np.divide(
                    matrix,
                    norms[:, None],
                    out=np.zeros_like(matrix),
                    where=norms[:, None] > 0,
                )
            # else: extreme components overflowed the norm to inf — leave
            # normalized=None so the Python fallback below handles those
            # cosines (clamped) instead of inf/inf -> 0.0 rows here.
        except Exception:  # noqa: BLE001 - numpy unavailable: python fallback below
            logger.warning("numpy candidate scoring unavailable; python fallback", exc_info=True)
            normalized = None

    if normalized is not None:
        return _score_blocked(
            chunks, normalized, norms, embedded_idx, min_similarity, top_k_per_chunk
        )

    # Python fallback (mixed dimensions or no NumPy): per-pair cosine.
    scored: list[CandidatePair] = []
    for i, ca in enumerate(chunks):
        per_chunk: list[CandidatePair] = []
        for j, cb in enumerate(chunks):
            if j <= i or ca.document_id == cb.document_id:
                continue  # same document -> versions, not contradictions
            sim = cosine_similarity(ca.embedding or [], cb.embedding or [])
            # Unscorable pairs (sim=None: missing/zero-norm/mismatched
            # embeddings) are kept deliberately — the min-similarity
            # filter applies only where scorable — so both-unembedded
            # corpora still produce candidates (sorted as 0.0 downstream).
            if sim is not None and sim < min_similarity:
                continue
            per_chunk.append(CandidatePair(chunk_a=ca, chunk_b=cb, similarity=sim))
        per_chunk.sort(
            key=lambda p: p.similarity if p.similarity is not None else 0.0, reverse=True
        )
        scored.extend(per_chunk[:top_k_per_chunk])
    return scored


async def find_candidates(
    session: AsyncSession,
    as_of: date | None = None,
    min_similarity: float = DEFAULT_CANDIDATE_MIN_SIMILARITY,
    max_pairs: int = DEFAULT_MAX_PAIRS,
    top_k_per_chunk: int = DEFAULT_TOP_K_PER_CHUNK,
    known_at: datetime | None = None,
) -> CandidateResult:
    """Generate cross-document candidate pairs from versions valid at `as_of`.

    Loads the tenant's valid chunks, scores them off-loop
    (`_score_candidates` in a thread — see module docstring), then
    applies the global similarity-descending order, the (scorable-only)
    `min_similarity` filter, and the `max_pairs` cap, assigning ranks.

    Args:
        session: Async session carrying the tenant scope.
        as_of: Validity date; `None` means today (local date at call).
        min_similarity: Minimum similarity for scorable pairs.
        max_pairs: Hard cap on returned pairs after global sort.
        top_k_per_chunk: Per-chunk partner bound before the global cap.
        known_at: Knowledge-time instant; `None` means now (UTC). Only
            versions believed at `known_at` are candidates, mirroring
            retrieval's belief filter.

    Returns:
        `CandidateResult` with the ranked pairs and the pool/considered/
        returned counts (`n_pairs_considered` is post-top-k).

    Raises:
        ValueError: If `max_pairs` or `top_k_per_chunk` is negative.
    """
    if max_pairs < 0:
        raise ValueError("max_pairs must be >= 0")
    if top_k_per_chunk < 0:
        raise ValueError("top_k_per_chunk must be >= 0")
    as_of = as_of or date.today()
    chunks = await _get_vigent_chunks(session, as_of, known_at)

    result = CandidateResult(n_chunks=len(chunks), as_of=as_of)

    # Scoring is O(N^2) CPU work; run it in a thread so a large scan never
    # blocks the event loop. Pair order/filters preserved in
    # _score_candidates (float sums may differ from the Python loop at ~1e-16).
    scored = await asyncio.to_thread(_score_candidates, chunks, min_similarity, top_k_per_chunk)

    result.n_pairs_considered = len(scored)

    # Global order by similarity desc (None as 0.0), then cap at max_pairs.
    scored.sort(key=lambda p: p.similarity if p.similarity is not None else 0.0, reverse=True)

    # Min-similarity filter applies only where the pair was scorable.
    filtered = [p for p in scored if p.similarity is None or p.similarity >= min_similarity]
    final = filtered[:max_pairs]
    for rank, pair in enumerate(final):
        pair.rank = rank
    result.pairs = final
    result.n_pairs_returned = len(final)
    return result


async def _get_vigent_chunks(
    session: AsyncSession, as_of: date, known_at: datetime | None = None
) -> list[CandidateChunk]:
    """Load chunks from versions valid at `as_of`, across documents.

    Validity is the half-open window ``valid_from <= as_of <
    eff_valid_to`` where ``eff_valid_to`` reconstructs the end as
    believed at `known_at` exactly like retrieval's `BELIEF_CTE`
    (successor-known-or-no-successor honours the stored end), excluding
    `revogada` versions; tenant scoping uses the bound `:tenant_id` parameter
    with the `COALESCE` guard (see `raw_tenant_params`), never string
    interpolation of values into SQL. The knowledge window
    (``known_from <= known_at < known_to``) mirrors retrieval's belief
    filter, so knowledge-closed (superseded) versions generate no
    stale candidates.

    Args:
        session: Async session carrying the tenant scope.
        as_of: Validity date to select against.
        known_at: Knowledge-time instant; `None` means now (UTC).

    Returns:
        Chunks ordered by document, version number, then `position`.
        Embeddings stored as JSON text are parsed; unparseable values
        become `None` (such chunks still participate, unscored).

    Raises:
        ValueError: If ``known_at`` is timezone-naive.
    """
    from palimpsesto.db.session import raw_tenant_params

    resolved_known_at = known_at or datetime.now(UTC)
    if resolved_known_at.tzinfo is None:
        raise ValueError("known_at must be timezone-aware (UTC)")
    if resolved_known_at > datetime.now(UTC):
        raise ValueError("known_at must not be in the future")
    tenant_params = raw_tenant_params(session)
    # The eff_valid_to CASE mirrors retrieval's BELIEF_CTE exactly
    # (successor-known-or-no-successor honours the stored end; a
    # successor not yet known at known_at leaves the predecessor
    # open-ended as believed then), so historical scans agree with
    # historical retrieval instead of diverging on stored valid_to.
    query = text("""
        WITH vigent AS (
            SELECT
                dv.id, dv.document_id, dv.version_no, dv.valid_from,
                dv.status, d.title,
                CASE
                    WHEN dv.valid_to IS NOT NULL AND (
                        EXISTS (
                            SELECT 1 FROM document_versions s
                            WHERE s.document_id = dv.document_id
                              AND s.tenant_id = dv.tenant_id
                              AND s.id != dv.id
                              AND s.valid_from = dv.valid_to
                              AND s.known_from <= :known_at
                              AND (s.known_to IS NULL OR :known_at < s.known_to)
                              AND s.status != 'revogada'
                        )
                        OR NOT EXISTS (
                            SELECT 1 FROM document_versions s2
                            WHERE s2.document_id = dv.document_id
                              AND s2.tenant_id = dv.tenant_id
                              AND s2.id != dv.id
                              AND s2.valid_from = dv.valid_to
                              AND s2.status != 'revogada'
                        )
                    )
                    THEN dv.valid_to
                    ELSE NULL
                END AS eff_valid_to
            FROM document_versions dv
            JOIN documents d ON d.id = dv.document_id
            WHERE dv.known_from <= :known_at
              AND (dv.known_to IS NULL OR :known_at < dv.known_to)
              AND d.tenant_id = COALESCE(:tenant_id, d.tenant_id)
              AND dv.tenant_id = COALESCE(:tenant_id, dv.tenant_id)
        )
        SELECT
            c.id, c.version_id, dv.document_id, dv.title, dv.version_no,
            c.section, c.page, c.text, c.embedding
        FROM chunks c
        JOIN vigent dv ON dv.id = c.version_id
        WHERE dv.valid_from <= :as_of
          AND (dv.eff_valid_to IS NULL OR :as_of < dv.eff_valid_to)
          AND dv.status != 'revogada'
          AND c.tenant_id = COALESCE(:tenant_id, c.tenant_id)
        ORDER BY dv.document_id, dv.version_no, c.position
    """)
    params: dict[str, object] = {"as_of": as_of, "known_at": resolved_known_at}
    params.update(tenant_params)
    rows = (await session.execute(query, params)).fetchall()
    chunks: list[CandidateChunk] = []
    for r in rows:
        emb = r[8]
        if isinstance(emb, str):
            import json

            try:
                emb = json.loads(emb)
            except (ValueError, TypeError):
                emb = None
        chunks.append(
            CandidateChunk(
                chunk_id=r[0],
                version_id=r[1],
                document_id=r[2],
                document_title=r[3],
                version_no=r[4],
                section=r[5],
                page=r[6],
                text=r[7],
                embedding=list(emb) if emb else None,
            )
        )
    return chunks


__all__ = [
    "CandidateChunk",
    "CandidatePair",
    "CandidateResult",
    "DEFAULT_CANDIDATE_MIN_SIMILARITY",
    "DEFAULT_MAX_PAIRS",
    "find_candidates",
]

"""Contradiction candidate generation (PALIMPSESTO.md §6 F6, phase 3).

Comparing all pairs is quadratic. Candidates:
- `as_of`: only chunks from versions VALID on that date
  (valid_from <= d AND (valid_to IS NULL OR d < valid_to) AND status != 'revogada').
- only pairs from DIFFERENT documents (same-document versions are versions,
  not contradictions).
- top-k per chunk + global `max_pairs`, `candidate_min_similarity` threshold.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.temporal.align import cosine_similarity

logger = logging.getLogger(__name__)

DEFAULT_CANDIDATE_MIN_SIMILARITY = 0.4
DEFAULT_MAX_PAIRS = 1000
DEFAULT_TOP_K_PER_CHUNK = 10


@dataclass
class CandidateChunk:
    """A chunk from a version valid at `as_of`."""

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
    """A pair of chunks from different documents, ordered by similarity."""

    chunk_a: CandidateChunk
    chunk_b: CandidateChunk
    similarity: float | None
    rank: int = 0


@dataclass
class CandidateResult:
    """Output of candidate generation."""

    pairs: list[CandidatePair] = field(default_factory=list)
    n_chunks: int = 0
    n_pairs_considered: int = 0
    n_pairs_returned: int = 0
    as_of: date | None = None


async def find_candidates(
    session: AsyncSession,
    as_of: date | None = None,
    min_similarity: float = DEFAULT_CANDIDATE_MIN_SIMILARITY,
    max_pairs: int = DEFAULT_MAX_PAIRS,
    top_k_per_chunk: int = DEFAULT_TOP_K_PER_CHUNK,
) -> CandidateResult:
    """Generate cross-document candidate pairs from vigent versions at `as_of`."""
    as_of = as_of or date.today()
    chunks = await _get_vigent_chunks(session, as_of)

    result = CandidateResult(n_chunks=len(chunks), as_of=as_of)

    # pairs from DIFFERENT documents only
    scored: list[CandidatePair] = []
    for i, ca in enumerate(chunks):
        per_chunk: list[CandidatePair] = []
        for cb in chunks[i + 1 :]:
            if ca.document_id == cb.document_id:
                continue  # same document -> versions, not contradictions
            sim = cosine_similarity(ca.embedding or [], cb.embedding or [])
            # if no embeddings, still allow as candidate with sim=None (filtered lower)
            if sim is not None and sim < min_similarity:
                continue
            if sim is None and (ca.embedding or cb.embedding):
                # one has embedding, other doesn't; can't score -> keep low
                pass
            per_chunk.append(CandidatePair(chunk_a=ca, chunk_b=cb, similarity=sim))
        per_chunk.sort(
            key=lambda p: p.similarity if p.similarity is not None else 0.0, reverse=True
        )
        scored.extend(per_chunk[:top_k_per_chunk])

    result.n_pairs_considered = len(scored)

    # global order by similarity desc; cap max_pairs
    scored.sort(key=lambda p: p.similarity if p.similarity is not None else 0.0, reverse=True)

    # apply min_similarity where scorable
    filtered = [p for p in scored if p.similarity is None or p.similarity >= min_similarity]
    final = filtered[:max_pairs]
    for rank, pair in enumerate(final):
        pair.rank = rank
    result.pairs = final
    result.n_pairs_returned = len(final)
    return result


async def _get_vigent_chunks(session: AsyncSession, as_of: date) -> list[CandidateChunk]:
    """Chunks from versions valid at `as_of`, across documents (tenant-scoped)."""
    from palimpsesto.db.session import raw_tenant_params

    tenant_params = raw_tenant_params(session)
    query = text("""
        SELECT
            c.id, c.version_id, dv.document_id, d.title, dv.version_no,
            c.section, c.page, c.text, c.embedding
        FROM chunks c
        JOIN document_versions dv ON dv.id = c.version_id
        JOIN documents d ON d.id = dv.document_id
        WHERE dv.valid_from <= :as_of
          AND (dv.valid_to IS NULL OR :as_of < dv.valid_to)
          AND dv.status != 'revogada'
          AND d.tenant_id = COALESCE(:tenant_id, d.tenant_id)
        ORDER BY dv.document_id, dv.version_no, c.position
    """)
    params: dict[str, object] = {"as_of": as_of}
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

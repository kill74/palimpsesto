"""Temporal retrieval engine with hybrid search (BM25 + vectors)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.config import settings
from palimpsesto.db.session import raw_tenant_params

_TSQUERY_SAFE_RE = re.compile(r"[^\w\-]", re.UNICODE)

# Raw SQL kept at module level so compilation is unit-testable. PostgreSQL
# casts MUST use `CAST(:param AS type)`: `text()` cannot parse `:param::type`
# (the `::` swallows the bind and asyncpg then rejects the literal `:`).
VECTOR_SQL = """
    SELECT
        c.id,
        c.version_id,
        c.section,
        c.position,
        c.page,
        c.text,
        1 - (c.embedding <=> CAST(:query_embedding AS vector)) AS similarity,
        c.text_source,
        c.ocr_confidence
    FROM chunks c
    WHERE c.version_id = ANY(:version_ids)
      AND c.embedding IS NOT NULL
      AND c.tenant_id = COALESCE(:tenant_id, c.tenant_id)
    ORDER BY c.embedding <=> CAST(:query_embedding AS vector)
    LIMIT :limit
"""

HYBRID_SQL = """
    SELECT
        c.id,
        c.version_id,
        c.section,
        c.position,
        c.page,
        c.text,
        (1 - (c.embedding <=> CAST(:query_embedding AS vector))) * :alpha +
        ts_rank(c.tsv, to_tsquery('portuguese', :tsquery)) * (1 - :alpha) AS score,
        c.text_source,
        c.ocr_confidence
    FROM chunks c
    WHERE c.version_id = ANY(:version_ids)
      AND (c.tsv @@ to_tsquery('portuguese', :tsquery) OR c.embedding IS NOT NULL)
      AND c.tenant_id = COALESCE(:tenant_id, c.tenant_id)
    ORDER BY score DESC
    LIMIT :limit
"""

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    """Result from retrieval search."""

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
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def low_confidence(self) -> bool:
        """True when OCR confidence is below the review threshold."""
        return self.ocr_confidence is not None and self.ocr_confidence < 0.6


class RetrievalError(Exception):
    """Error during retrieval."""


class TemporalRetriever:
    """Retrieval engine with temporal filtering and hybrid search."""

    def __init__(
        self,
        session: AsyncSession,
        embedding_dim: int | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
        hybrid_alpha: float | None = None,
    ) -> None:
        """Bind session; retrieval knobs default to settings."""
        self.session = session
        # `is None`: an explicit 0 (BM25-only / no floor) is a valid value and
        # must not fall back to the settings default (falsy `or` bug).
        self.embedding_dim = embedding_dim if embedding_dim is not None else settings.embedding_dim
        self.top_k = top_k if top_k is not None else settings.retrieval_top_k
        self.min_score = min_score if min_score is not None else settings.retrieval_min_score
        self.hybrid_alpha = hybrid_alpha if hybrid_alpha is not None else settings.hybrid_alpha

    async def search(
        self,
        query: str,
        as_of: date | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
        hybrid_alpha: float | None = None,
        known_as_of: datetime | None = None,
    ) -> list[SearchResult]:
        """Search for relevant chunks.

        Args:
            query: Search query.
            as_of: Valid-time date for filtering (if None, uses current date).
            top_k: Number of results to return.
            min_score: Minimum similarity score.
            hybrid_alpha: Weight for hybrid search (0=BM25, 1=vector).
            known_as_of: Knowledge-time instant (UTC); None = now (current belief).

        Returns:
            List of search results.

        Raises:
            RetrievalError: If the underlying retrieval query fails.
            ValueError: If `known_as_of` is naive or in the future.
        """
        top_k = top_k if top_k is not None else self.top_k
        min_score = min_score if min_score is not None else self.min_score
        hybrid_alpha = hybrid_alpha if hybrid_alpha is not None else self.hybrid_alpha
        as_of = as_of or date.today()
        known_at = known_as_of or datetime.now(UTC)
        if known_at.tzinfo is None:
            raise ValueError("known_as_of must be timezone-aware (UTC)")
        if known_at > datetime.now(UTC):
            raise ValueError("known_as_of must not be in the future")

        try:
            # Get valid versions at as_of date, as believed at known_at
            valid_versions = await self._get_valid_versions(as_of, known_at)
            if not valid_versions:
                logger.info(f"No valid versions at {as_of}")
                return []

            version_ids = [v[0] for v in valid_versions]  # Extract version IDs

            # Perform hybrid search
            if hybrid_alpha == 0:
                # Pure BM25 search
                results = await self._bm25_search(query, version_ids, top_k, min_score)
            elif hybrid_alpha == 1:
                # Pure vector search
                results = await self._vector_search(query, version_ids, top_k, min_score)
            else:
                # Hybrid search
                results = await self._hybrid_search(
                    query, version_ids, top_k, min_score, hybrid_alpha
                )

            # Enrich results with document information
            return await self._enrich_results(results, valid_versions)

        except Exception as e:
            logger.exception("Search failed")
            raise RetrievalError(f"Search failed: {e}") from e

    async def _get_valid_versions(
        self, as_of: date, known_at: datetime | None = None
    ) -> list[tuple[Any, ...]]:
        """Versions valid at `as_of`, as believed at `known_at` (tenant-scoped).

        Historical valid-time reconstruction: a row whose knowledge interval
        was still open at `known_at` is treated as having an open `valid_to`
        (it was not closed yet), so re-querying a past instant is stable after
        later corrections (ADR 0002).
        """
        known_at = known_at or datetime.now(UTC)
        tenant_params = raw_tenant_params(self.session)
        query = text("""
            WITH belief AS (
                SELECT
                    dv.id,
                    dv.document_id,
                    dv.version_no,
                    dv.valid_from,
                    dv.valid_to,
                    dv.status,
                    CASE WHEN dv.known_to IS NULL OR dv.known_to > :known_at
                         THEN NULL ELSE dv.valid_to END AS eff_valid_to
                FROM document_versions dv
                WHERE dv.known_from <= :known_at
                  AND (dv.known_to IS NULL OR :known_at < dv.known_to)
            )
            SELECT
                dv.id,
                dv.document_id,
                dv.version_no,
                dv.valid_from,
                dv.valid_to,
                dv.status,
                d.title
            FROM belief dv
            JOIN documents d ON d.id = dv.document_id
            WHERE dv.valid_from <= :as_of
              AND (dv.eff_valid_to IS NULL OR :as_of < dv.eff_valid_to)
              AND dv.status != 'revogada'
              AND d.tenant_id = COALESCE(:tenant_id, d.tenant_id)
            ORDER BY dv.document_id, dv.version_no
        """)
        params: dict[str, Any] = {"as_of": as_of, "known_at": known_at}
        params.update(tenant_params)
        result = await self.session.execute(query, params)
        return [tuple(r) for r in result.fetchall()]

    async def _bm25_search(
        self,
        query: str,
        version_ids: list[int],
        top_k: int,
        min_score: float,
    ) -> list[dict[str, Any]]:
        """Perform BM25 (full-text) search."""
        if not version_ids:
            return []

        # Convert query to tsquery
        tsquery = self._build_tsquery(query)
        tenant_params = raw_tenant_params(self.session)

        query_sql = text("""
            SELECT
                c.id,
                c.version_id,
                c.section,
                c.position,
                c.page,
                c.text,
                ts_rank(c.tsv, to_tsquery('portuguese', :tsquery)) AS rank,
                c.text_source,
                c.ocr_confidence
            FROM chunks c
            WHERE c.version_id = ANY(:version_ids)
              AND c.tsv @@ to_tsquery('portuguese', :tsquery)
              AND c.tenant_id = COALESCE(:tenant_id, c.tenant_id)
            ORDER BY rank DESC
            LIMIT :limit
        """)

        params: dict[str, Any] = {
            "tsquery": tsquery,
            "version_ids": version_ids,
            "limit": top_k,
        }
        params.update(tenant_params)
        result = await self.session.execute(query_sql, params)
        rows = result.fetchall()

        # Filter by minimum score
        results = []
        for row in rows:
            score = row[6]  # rank is the 7th column (0-indexed: 6)
            if score >= min_score:
                results.append(
                    {
                        "chunk_id": row[0],
                        "version_id": row[1],
                        "section": row[2],
                        "position": row[3],
                        "page": row[4],
                        "text": row[5],
                        "score": float(score),
                        "text_source": row[7],
                        "ocr_confidence": row[8],
                        "type": "bm25",
                    }
                )

        return results

    async def _vector_search(
        self,
        query: str,
        version_ids: list[int],
        top_k: int,
        min_score: float,
    ) -> list[dict[str, Any]]:
        """Perform vector (cosine similarity) search."""
        if not version_ids:
            return []

        # Get query embedding from Ollama
        query_embedding = await self._get_embedding(query)
        if not query_embedding:
            return []

        tenant_params = raw_tenant_params(self.session)
        query_sql = text(VECTOR_SQL)

        params: dict[str, Any] = {
            "query_embedding": str(query_embedding),
            "version_ids": version_ids,
            "limit": top_k,
        }
        params.update(tenant_params)
        result = await self.session.execute(query_sql, params)
        rows = result.fetchall()

        # Filter by minimum score
        results = []
        for row in rows:
            score = float(row[6])  # similarity is the 7th column
            if score >= min_score:
                results.append(
                    {
                        "chunk_id": row[0],
                        "version_id": row[1],
                        "section": row[2],
                        "position": row[3],
                        "page": row[4],
                        "text": row[5],
                        "score": score,
                        "text_source": row[7],
                        "ocr_confidence": row[8],
                        "type": "vector",
                    }
                )

        return results

    async def _hybrid_search(
        self,
        query: str,
        version_ids: list[int],
        top_k: int,
        min_score: float,
        alpha: float,
    ) -> list[dict[str, Any]]:
        """Perform hybrid search combining BM25 and vector search."""
        if not version_ids:
            return []

        # Get query embedding from Ollama
        query_embedding = await self._get_embedding(query)

        # Convert query to tsquery
        tsquery = self._build_tsquery(query)

        if query_embedding:
            # Hybrid search with both BM25 and vector
            tenant_params = raw_tenant_params(self.session)
            query_sql = text(HYBRID_SQL)

            params: dict[str, Any] = {
                "query_embedding": str(query_embedding),
                "tsquery": tsquery,
                "version_ids": version_ids,
                "alpha": alpha,
                "limit": top_k,
            }
            params.update(tenant_params)
            result = await self.session.execute(query_sql, params)
        else:
            # Fall back to BM25 only
            return await self._bm25_search(query, version_ids, top_k, min_score)

        rows = result.fetchall()

        # Filter by minimum score
        results = []
        for row in rows:
            score = float(row[6])  # score is the 7th column
            if score >= min_score:
                results.append(
                    {
                        "chunk_id": row[0],
                        "version_id": row[1],
                        "section": row[2],
                        "position": row[3],
                        "page": row[4],
                        "text": row[5],
                        "score": score,
                        "text_source": row[7],
                        "ocr_confidence": row[8],
                        "type": "hybrid",
                    }
                )

        return results

    async def _get_embedding(self, text_content: str) -> list[float] | None:
        """Get embedding vector from Ollama."""
        import httpx

        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{settings.ollama_base_url}/api/embeddings",
                    json={
                        "model": settings.embedding_model,
                        "prompt": text_content,
                    },
                    timeout=30.0,
                )
                response.raise_for_status()
                data = response.json()
                return cast("list[float] | None", data.get("embedding"))
        except Exception as e:
            logger.warning(f"Failed to get embedding: {e}")
            return None

    def _build_tsquery(self, query: str) -> str:
        """Convert query text to tsquery format."""
        # Simple approach: convert words to tsquery with OR
        words = query.lower().split()
        # Remove common stop words (PT-PT + EN)
        stop_words = {
            # Português
            "de",
            "da",
            "do",
            "das",
            "dos",
            "em",
            "na",
            "no",
            "nas",
            "nos",
            "um",
            "uma",
            "uns",
            "umas",
            "o",
            "a",
            "os",
            "as",
            "e",
            "é",
            "que",
            # English
            "what",
            "are",
            "the",
            "is",
            "of",
            "to",
            "in",
            "for",
            "on",
            "with",
        }
        filtered_words = [w for w in words if w not in stop_words]

        if not filtered_words:
            filtered_words = words  # Fall back to all words if everything was filtered

        # Sanitize: strip tsquery operators/metachars to prevent tsquery injection / malformed query.
        safe = [_TSQUERY_SAFE_RE.sub("", w) for w in filtered_words]
        safe = [w for w in safe if w]
        if not safe:
            safe = ["placeholder_no_match"]  # never produce empty/invalid tsquery
        return " | ".join(safe)

    async def _enrich_results(
        self,
        results: list[dict[str, Any]],
        valid_versions: list[tuple[Any, ...]],
    ) -> list[SearchResult]:
        """Enrich search results with document information."""
        # Create a map of version_id to version info
        version_map = {v[0]: v for v in valid_versions}

        enriched = []
        for result in results:
            version_id = result["version_id"]
            version_info = version_map.get(version_id)

            if version_info:
                enriched.append(
                    SearchResult(
                        chunk_id=result["chunk_id"],
                        document_id=version_info[1],
                        document_title=version_info[6],  # title is the 7th column
                        version_id=version_id,
                        version_no=version_info[2],
                        valid_from=version_info[3],
                        valid_to=version_info[4],
                        section=result["section"],
                        position=result["position"],
                        page=result["page"],
                        text=result["text"],
                        score=result["score"],
                        text_source=result.get("text_source", "native"),
                        ocr_confidence=result.get("ocr_confidence"),
                        metadata={"search_type": result["type"]},
                    )
                )

        return enriched

"""Temporal retrieval engine with hybrid search (BM25 + vectors).

Purpose: find document chunks valid at a given valid-time date, *as
believed* at a given knowledge-time instant (bitemporal), optionally
restricted to the caller's tenant. This module is the read path for
search/ask: it selects candidate versions with a SQL CTE, runs one of
three ranking modes over their chunks, and enriches hits back into
`SearchResult`s.

Design decisions and invariants:

- Bitemporal belief (`_get_valid_versions`): a version row is a candidate
  only if its knowledge interval covers `known_at`
  (`known_from <= known_at < known_to`, with open `known_to` = current
  belief). Inside the CTE, `eff_valid_to` reconstructs what the row's
  valid-time end *was believed to be* at `known_at`: a row already
  closed in knowledge keeps its stored `valid_to`; a still-open row is
  treated as having no valid-time end — *except* the future-successor
  cap (see the method docstring), which stops a predecessor and its
  already-known successor from both matching beyond the successor's
  start. Re-querying a past knowledge instant is therefore stable after
  later corrections (ADR 0002). Revoked versions (`status='revogada'`)
  never match.
- Modes by `hybrid_alpha`: `0` = pure BM25 (`ts_rank` over the Portuguese
  `tsv` column), `1` = pure vector (pgvector cosine), anything else =
  hybrid SQL blending both terms (`alpha` weights the vector term).
  Explicit `0`/`1` per-call or per-instance overrides are respected
  (`is not None` checks — `0` is a meaningful mode, not "unset").
- Degradation when embeddings are unavailable (Ollama down, breaker
  open, empty or wrong-dimension vector — see `_get_embedding`): vector
  mode returns `[]`; hybrid mode falls back to BM25-only; BM25 mode is
  unaffected. Embedding failure never fails the whole search.
- `min_score` filtering happens in Python *after* the SQL `LIMIT`, so a
  search may legitimately return fewer than `top_k` rows.
- Tenant scoping: every SQL statement takes `raw_tenant_params` and
  applies `tenant_id = COALESCE(:tenant_id, tenant_id)` — pinned to the
  session tenant when set, unscoped when `None` (trusted/internal or
  pre-tenant contexts).
- The `VECTOR_SQL`/`HYBRID_SQL` constants stay at module level so their
  text (and the positional column contract of the results — score is
  column index 6) is unit-testable without a database.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.config import settings
from palimpsesto.db.session import raw_tenant_params

_TSQUERY_SAFE_RE = re.compile(r"[^\w\-]", re.UNICODE)

# Raw SQL kept at module level so compilation is unit-testable. PostgreSQL
# casts MUST use `CAST(:param AS type)`: `text()` cannot parse `:param::type`
# (the `::` swallows the bind and asyncpg then rejects the literal `:`).
# Positional contract: the SELECT column order below is load-bearing —
# `_vector_search`/`_hybrid_search` read `row[6]` as the score and
# `_bm25_search` reads the same index for `ts_rank`. Reordering columns
# here silently corrupts scores.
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
        COALESCE(1 - (c.embedding <=> CAST(:query_embedding AS vector)), 0.0) * :alpha +
        COALESCE(ts_rank(c.tsv, to_tsquery('portuguese', :tsquery)), 0.0) * (1 - :alpha) AS score,
        c.text_source,
        c.ocr_confidence
    FROM chunks c
    WHERE c.version_id = ANY(:version_ids)
      AND (c.tsv @@ to_tsquery('portuguese', :tsquery) OR c.embedding IS NOT NULL)
      AND c.tenant_id = COALESCE(:tenant_id, c.tenant_id)
    ORDER BY score DESC NULLS LAST
    LIMIT :limit
"""

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    """One retrieved chunk, enriched with its document/version provenance.

    Attributes:
        chunk_id: `chunks.id` of the hit.
        document_id: Owning document (from the belief CTE row).
        document_title: Owning document title at belief time.
        version_id: `document_versions.id` the chunk belongs to.
        version_no: Human version number within the document.
        valid_from: Version valid-time start (stored value).
        valid_to: Version stored valid-time end, or `None` if open-ended.
            This is the *stored* end, not the CTE's `eff_valid_to`: a row
            selected under historical belief may show a later stored end.
        section: Chunk section heading, if any.
        position: Chunk position within its version.
        page: Source page, if known.
        text: Chunk text.
        score: Ranking score in the mode's units (BM25 `ts_rank`, vector
            cosine similarity, or the hybrid blend) — not comparable
            across modes.
        text_source: `"native"` (embedded text) or OCR-derived source.
        ocr_confidence: OCR confidence in [0, 1], or `None` when not OCR.
        metadata: Search provenance set by `_enrich_results`, currently
            `{"search_type": "bm25"|"vector"|"hybrid"}`.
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
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def low_confidence(self) -> bool:
        """Whether OCR text should be flagged for human review.

        True only when an OCR confidence is present *and* below 0.6;
        native-text chunks (`ocr_confidence is None`) are never flagged.
        """
        return self.ocr_confidence is not None and self.ocr_confidence < 0.6


class RetrievalError(Exception):
    """Retrieval failure surfaced to callers of `TemporalRetriever.search`.

    Wraps any failure inside the search body (version selection, ranking
    SQL, enrichment), chained from the original exception. Deliberately
    NOT raised for: invalid `known_as_of` (plain `ValueError`, raised
    before the try block), "no valid versions" (empty result), or
    unavailable embeddings (degraded ranking, see module docstring).
    """


class TemporalRetriever:
    """Bitemporal, tenant-scoped hybrid retriever over document chunks.

    Stateless apart from the bound async session and the resolved knobs
    below; construct one per request/session. Thread/async safety follows
    the session's: concurrent searches on one instance share the session
    and must tolerate interleaved statement execution (no cross-call
    mutable state is kept on `self`).
    """

    def __init__(
        self,
        session: AsyncSession,
        embedding_dim: int | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
        hybrid_alpha: float | None = None,
    ) -> None:
        """Bind an async session and resolve retrieval knobs.

        Args:
            session: Async SQLAlchemy session used for all queries
                (its tenant context feeds `raw_tenant_params`).
            embedding_dim: Expected embedding dimension; `_get_embedding`
                validates returned vectors against this value (defaulting
                to `settings.embedding_dim` via the `is not None` check).
            top_k: Default SQL `LIMIT` per search.
            min_score: Default post-query score floor (mode units).
            hybrid_alpha: Default mode/blend selector: `0` BM25-only,
                `1` vector-only, otherwise the hybrid blend weight.

        All knobs use explicit `is not None` checks (see inline comment):
        an explicit `hybrid_alpha=0` or `min_score=0` is a real choice and
        must not fall back to settings via a falsy `or`.
        """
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
        """Search chunks valid at `as_of`, as believed at `known_as_of`.

        Pipeline: validate `known_as_of` -> select belief versions
        (`_get_valid_versions`; none -> `[]` without ranking) -> rank
        their chunks in the mode chosen by `hybrid_alpha` -> enrich hits
        with document provenance. Per-call knobs override instance
        defaults via `is not None`, so `hybrid_alpha=0` (BM25-only) and
        `min_score=0` are honoured. Embedding unavailability degrades by
        mode instead of failing (vector -> `[]`, hybrid -> BM25-only).

        Args:
            query: Free-text query (embedded and/or converted to a
                sanitised OR tsquery, depending on mode).
            as_of: Valid-time date to search at; `None` means today.
            top_k: SQL limit before `min_score` filtering (results may
                therefore be fewer than `top_k`).
            min_score: Score floor in the active mode's units.
            hybrid_alpha: `0` = BM25-only, `1` = vector-only, any other
                value = hybrid blend weighted toward vector by `alpha`.
            known_as_of: Knowledge-time instant; `None` means now
                (current belief). Must be timezone-aware and not in the
                future — there is no "belief" from future instants.

        Returns:
            `SearchResult`s ordered by the ranking SQL (score-ranked,
            not necessarily sorted after Python-side filtering/enrichment;
            enrichment preserves ranking order).

        Raises:
            ValueError: If `known_as_of` is naive or in the future. Raised
                before the guarded body, so it is NOT wrapped.
            RetrievalError: On any failure inside version selection,
                ranking, or enrichment (chained from the cause).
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
            valid_versions = await self._get_valid_versions(as_of, known_at)
            if not valid_versions:
                logger.info(f"No valid versions at {as_of}")
                return []

            version_ids = [v[0] for v in valid_versions]

            if hybrid_alpha == 0:
                results = await self._bm25_search(query, version_ids, top_k, min_score)
            elif hybrid_alpha == 1:
                results = await self._vector_search(query, version_ids, top_k, min_score)
            else:
                results = await self._hybrid_search(
                    query, version_ids, top_k, min_score, hybrid_alpha
                )

            return await self._enrich_results(results, valid_versions)

        except Exception as e:
            logger.exception("Search failed")
            raise RetrievalError(f"Search failed: {e}") from e

    async def _get_valid_versions(
        self, as_of: date, known_at: datetime | None = None
    ) -> list[tuple[Any, ...]]:
        """Versions valid at `as_of`, as believed at `known_at` (tenant-scoped).

        The `belief` CTE first keeps only rows whose knowledge interval
        covers `known_at`, then computes `eff_valid_to` — the valid-time
        end *as believed then* — with three branches:

        1. Row already closed in knowledge (`known_to <= known_at`): keep
           its stored `valid_to` (that closing was already known).
        2. Row still open in knowledge (`known_to IS NULL`) but capped by
           an already-known successor (`s.valid_from = dv.valid_to` and
           `s.known_from <= known_at`, same document/tenant): honour the
           cap. Without this exception a future-scheduled successor and
           its predecessor would both match `as_of` beyond the successor's
           start.
        3. Otherwise: `NULL` (open-ended as believed then) — a row whose
           knowledge interval was still open at `known_at` was not yet
           closed, even if a later correction has since closed it. This
           is what makes re-querying a past instant stable (ADR 0002).

        The outer query then requires `valid_from <= as_of <
        eff_valid_to` (end-exclusive), excludes `status='revogada'`, and
        applies the session tenant via `COALESCE(:tenant_id, ...)`.
        Rows are `(id, document_id, version_no, valid_from, valid_to,
        status, title)` — note `valid_to` here is the *stored* end; the
        effective end only gates selection. `_enrich_results` depends on
        these positional indices.

        Args:
            as_of: Valid-time date to test inclusion for.
            known_at: Knowledge-time instant; `None` means now (UTC).

        Returns:
            Believed-valid version rows ordered by `(document_id,
            version_no)`.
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
                    CASE
                         WHEN dv.known_to IS NULL AND dv.valid_to IS NOT NULL
                              AND EXISTS (
                                  SELECT 1 FROM document_versions s
                                  WHERE s.document_id = dv.document_id
                                    AND s.tenant_id = dv.tenant_id
                                    AND s.id != dv.id
                                    AND s.valid_from = dv.valid_to
                                    AND s.known_from <= :known_at
                                    AND (s.known_to IS NULL OR :known_at < s.known_to)
                                    AND s.status != 'revogada'
                              )
                         THEN dv.valid_to
                         ELSE NULL
                    END AS eff_valid_to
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
        """Rank with `ts_rank` over the Portuguese `tsv` column only.

        Needs no embedding, so this is also the degradation target for
        hybrid mode. Rows at or above `min_score` are returned as dicts
        (see `_vector_search` for the shared dict contract) with
        `type="bm25"`; filtering happens after the SQL `LIMIT`.

        Args:
            query: Free text converted by `_build_tsquery`.
            version_ids: Believed-valid versions to search within.
            top_k: SQL row limit before score filtering.
            min_score: Minimum `ts_rank` to keep.

        Returns:
            Score-filtered chunk dicts, best rank first (SQL order).
            `[]` immediately when `version_ids` is empty.
        """
        if not version_ids:
            return []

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

        # `row[6]` is `ts_rank` (see the positional contract on VECTOR_SQL).
        results = []
        for row in rows:
            score = row[6]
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
        """Rank by pgvector cosine similarity (`VECTOR_SQL`).

        Degradation: returns `[]` (without touching SQL) when the query
        embedding is unavailable — empty version set, Ollama failure, or
        dimension mismatch (see `_get_embedding`). Only chunks with a
        non-NULL embedding participate (SQL-side).

        The return-dict contract is shared by `_bm25_search` and
        `_hybrid_search`: keys `chunk_id`, `version_id`, `section`,
        `position`, `page`, `text`, `score`, `text_source`,
        `ocr_confidence`, and `type` (the mode name, later surfaced as
        `metadata["search_type"]`).

        Args:
            query: Text embedded via `_get_embedding`.
            version_ids: Believed-valid versions to search within.
            top_k: SQL row limit before score filtering.
            min_score: Minimum cosine similarity to keep.

        Returns:
            Score-filtered chunk dicts in SQL similarity order.
        """
        if not version_ids:
            return []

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

        # `row[6]` is cosine similarity (see the positional contract).
        results = []
        for row in rows:
            score = float(row[6])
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
        """Rank with the blended score in `HYBRID_SQL`, or degrade to BM25.

        Blend: `alpha * cosine_similarity + (1 - alpha) * ts_rank`, over
        chunks matching the tsquery OR carrying an embedding (a purely
        vector-matched chunk simply contributes a zero rank term).
        Degradation: when `_get_embedding` yields nothing, this delegates
        wholesale to `_bm25_search` with the same `top_k`/`min_score`, so
        hybrid callers still get keyword results during an Ollama outage.

        Args:
            query: Text both embedded and converted to a tsquery.
            version_ids: Believed-valid versions to search within.
            top_k: SQL row limit before score filtering.
            min_score: Minimum blended score to keep (note the BM25
                fallback applies the same numeric floor to `ts_rank`,
                whose scale differs from the blend's).
            alpha: Vector weight in (0, 1) excluding the pure modes,
                which `search` routes elsewhere.

        Returns:
            Score-filtered chunk dicts (`type="hybrid"`, or `"bm25"` on
            the fallback path), best score first.
        """
        if not version_ids:
            return []

        query_embedding = await self._get_embedding(query)
        tsquery = self._build_tsquery(query)

        if query_embedding:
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
            return await self._bm25_search(query, version_ids, top_k, min_score)

        rows = result.fetchall()

        # `row[6]` is the blended score (see the positional contract).
        # Defensive: a NULL score (should be impossible with the COALESCE
        # above) skips the row instead of crashing the whole search.
        results = []
        for row in rows:
            if row[6] is None:
                continue
            score = float(row[6])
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
        """Get a query embedding via a fresh `OllamaClient` (retries + breaker).

        A fresh client per call is fine because all resilience state is in
        the module-global breaker (keyed by origin), and the client uses
        settings defaults. Every failure mode degrades to `None` (logged
        as a warning) rather than raising, so the caller can degrade by
        mode: transport/breaker errors, an empty vector, and — critically
        — a wrong-dimension vector, which would otherwise reach the
        pgvector `CAST` and fail the whole query. The dimension check
        compares against this retriever's `embedding_dim` (constructor
        argument, defaulting to `settings.embedding_dim`).

        Args:
            text_content: Query text to embed.

        Returns:
            Embedding of exactly `self.embedding_dim` floats, or
            `None` when unavailable/unusable.
        """
        from palimpsesto.llm.client import OllamaClient

        try:
            vec = await OllamaClient().embed(text_content)
        except Exception as e:  # noqa: BLE001 - degraded search, logged below
            logger.warning(f"Failed to get embedding: {e}")
            return None
        if not vec:
            return None
        if len(vec) != self.embedding_dim:
            logger.warning(
                "Embedding dimension mismatch: got %s, expected %s",
                len(vec),
                self.embedding_dim,
            )
            return None
        return vec

    def _build_tsquery(self, query: str) -> str:
        r"""Build a safe OR tsquery string from free-text `query`.

        Safety invariant: the returned string is a well-formed Portuguese
        `to_tsquery` operand built only from word characters and hyphens
        joined by ` | `. User input can therefore never inject tsquery
        operators (`&`, `|`, `!`, `<->`, `:*`, parentheses, quotes) or
        produce a syntax error: every token is stripped of characters
        outside `[^\w-]` (Unicode `\w`, so PT-PT accented letters are
        kept), and tokens that become empty are dropped. If nothing
        survives — e.g. a query of pure punctuation — a literal
        `placeholder_no_match` term is returned, which simply matches no
        chunk instead of yielding an empty/invalid tsquery. Hyphens
        inside words are preserved (they are not operator syntax here).

        Stop words: common PT-PT + EN function words are dropped first;
        if that would empty the query, all original words are kept as a
        fallback. Duplicate words are not deduplicated.

        Args:
            query: Raw user query text.

        Returns:
            Sanitised ` | `-joined tsquery operand string.
        """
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
        """Join ranked chunk dicts back to their believed-valid versions.

        `valid_versions` rows are the belief-CTE tuples
        `(id, document_id, version_no, valid_from, valid_to, status,
        title)`; this reads them positionally (`[1]` document, `[2]`
        version number, `[3]`/`[4]` stored validity, `[6]` title). A hit
        whose `version_id` is absent from the map is silently dropped —
        it cannot happen when `results` were searched over exactly these
        versions, so absence means an internal contract break, not a
        user-visible condition. Ranking order is preserved, and each
        result's mode is recorded as `metadata={"search_type": type}`.

        Args:
            results: Chunk dicts from a `_bm25_search`/`_vector_search`/
                `_hybrid_search` call.
            valid_versions: Rows from `_get_valid_versions` for the same
                search.

        Returns:
            `SearchResult`s in the input ranking order.
        """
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

"""Temporal retrieval engine with hybrid search (BM25 + vectors).

Purpose: find document chunks valid at a given valid-time date, *as
believed* at a given knowledge-time instant (bitemporal), optionally
restricted to the caller's tenant. This module is the read path for
search/ask: each ranking query embeds the shared belief CTE
(`BELIEF_CTE`) in SQL, runs one of three ranking modes over the chunks
of believed-valid versions, and enriches only the returned hits back
into `SearchResult`s (`_get_versions_by_ids`).

Design decisions and invariants:

- Bitemporal belief (`BELIEF_CTE`, also used by `_get_valid_versions`):
  a version row is a candidate only if its knowledge interval covers
  `known_at` (`known_from <= known_at < known_to`, with open
  `known_to` = current belief). Inside the CTE, `eff_valid_to`
  reconstructs what the row's valid-time end *was believed to be* at
  `known_at`: the stored `valid_to` is honoured when the successor
  capping it was already known at `known_at`, or when no successor
  ever starts at `valid_to` (an explicit expiry with no successor —
  expiring documents must not match forever). When a successor
  exists but was not yet known at `known_at`, the row is treated as
  open-ended *as believed then*, which keeps re-querying a past
  knowledge instant stable after later corrections (ADR 0002) and
  stops a predecessor and its already-known successor from both
  matching beyond the successor's start.
  Revoked versions (`status='revogada'`) never match. The tenant
  filter lives inside the CTE, joined through `documents`.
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
- The `BM25_SQL`/`VECTOR_SQL`/`HYBRID_SQL` constants stay at module
  level (composed from `BELIEF_CTE`) so their text (and the positional
  column contract of the results — score is column index 6) is
  unit-testable without a database. No ranking query materialises the
  whole valid corpus in Python: belief filtering happens in SQL and
  enrichment fetches only the versions behind the returned hits.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.config import settings
from palimpsesto.db.session import raw_tenant_params

_TSQUERY_TOKEN_RE = re.compile(r"\d+\.\d+|[\w]+(?:-[\w]+)*", re.UNICODE)

# Raw SQL kept at module level so compilation is unit-testable. PostgreSQL
# casts MUST use `CAST(:param AS type)`: `text()` cannot parse `:param::type`
# (the `::` swallows the bind and asyncpg then rejects the literal `:`).
# Positional contract: the SELECT column order below is load-bearing —
# `_vector_search`/`_hybrid_search` read `row[6]` as the score and
# `_bm25_search` reads the same index for `ts_rank`. Reordering columns
# here silently corrupts scores.
#
# `BELIEF_CTE` is the shared believed-valid version set: `belief_raw`
# carries the knowledge-interval filter, the `eff_valid_to`
# successor-cap CASE (verbatim from the former `_get_valid_versions`
# query) and the tenant filter (joined through `documents`); `belief`
# then applies the valid-time window and the revoked-status exclusion.
# Every ranking query joins `belief` instead of materialising the whole
# valid corpus in Python and pushing a giant version-id array down.
# The ranking SQL is composed with `"".join` over module-level constants
# (never user input), keeping every query static text — no f-string or
# %-format interpolation for bandit (B608) to flag.
BELIEF_CTE = """belief_raw AS (
    SELECT
        dv.id,
        dv.document_id,
        dv.version_no,
        dv.valid_from,
        dv.valid_to,
        dv.status,
        d.title,
        CASE
             WHEN dv.valid_to IS NOT NULL
                  AND (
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
),
belief AS (
    SELECT
        id,
        document_id,
        version_no,
        valid_from,
        valid_to,
        status,
        title
    FROM belief_raw
    WHERE valid_from <= :as_of
      AND (eff_valid_to IS NULL OR :as_of < eff_valid_to)
      AND status != 'revogada'
)"""

# Materialized tsquery CTE: under generic plans PostgreSQL would
# otherwise re-parse to_tsquery('portuguese', :tsquery) for every row
# examined (~2.5us x corpus size). MATERIALIZED evaluates it once.
# Provenance columns (belief document/version/title/validity) ride along
# after ocr_confidence so search() needs no second enrichment query;
# score stays at positional index 6 in every ranking SELECT.
BM25_SQL = "".join(  # noqa: FLY002 - join (not f-string) keeps Bandit B608 clean
    [
        "\n    WITH q AS MATERIALIZED (SELECT to_tsquery('portuguese', :tsquery) AS t), ",
        BELIEF_CTE,
        """
    SELECT
        c.id,
        c.version_id,
        c.section,
        c.position,
        c.page,
        c.text,
        ts_rank(c.tsv, (SELECT t FROM q)) AS rank,
        c.text_source,
        c.ocr_confidence,
        b.document_id,
        b.version_no,
        b.valid_from,
        b.valid_to,
        b.status,
        b.title
    FROM chunks c
    JOIN belief b ON b.id = c.version_id
    WHERE c.tsv @@ (SELECT t FROM q)
      AND c.tenant_id = COALESCE(:tenant_id, c.tenant_id)
    ORDER BY rank DESC, c.id
    LIMIT :limit
    """,
    ]
)

VECTOR_SQL = "".join(  # noqa: FLY002 - join (not f-string) keeps Bandit B608 clean
    [
        "\n    WITH ",
        BELIEF_CTE,
        """
    SELECT
        c.id,
        c.version_id,
        c.section,
        c.position,
        c.page,
        c.text,
        1 - (c.embedding <=> CAST(:query_embedding AS vector)) AS similarity,
        c.text_source,
        c.ocr_confidence,
        b.document_id,
        b.version_no,
        b.valid_from,
        b.valid_to,
        b.status,
        b.title
    FROM chunks c
    JOIN belief b ON b.id = c.version_id
    WHERE c.embedding IS NOT NULL
      AND c.tenant_id = COALESCE(:tenant_id, c.tenant_id)
    ORDER BY c.embedding <=> CAST(:query_embedding AS vector), c.id
    LIMIT :limit
    """,
    ]
)

# Two-branch candidate generation: `vec` takes the nearest `:cand_limit`
# embedded chunks (so an ivfflat KNN scan can serve the branch) and `bm`
# takes the top `:cand_limit` full-text matches. Only `vec` computes the
# 1024-d distance up front; `bm` defers it to a PK join on the <=2*cand_limit
# deduped candidates in the final SELECT (identical blend arithmetic).
# `combined` dedupes chunks found by both branches via UNION ALL + GROUP BY
# with MAX, and the outer SELECT blends with COALESCE so a term a branch
# could not compute counts as 0.0, exactly as the former single-scan blend did.
HYBRID_SQL = "".join(  # noqa: FLY002 - join (not f-string) keeps Bandit B608 clean
    [
        "\n    WITH q AS MATERIALIZED (SELECT to_tsquery('portuguese', :tsquery) AS t), ",
        BELIEF_CTE,
        """,
    vec AS (
        SELECT
            c.id AS chunk_id,
            c.version_id,
            c.section,
            c.position,
            c.page,
            c.text,
            1 - (c.embedding <=> CAST(:query_embedding AS vector)) AS vsim,
            ts_rank(c.tsv, (SELECT t FROM q)) AS frank,
            c.text_source,
            c.ocr_confidence,
            b.document_id,
            b.version_no,
            b.valid_from,
            b.valid_to,
            b.status,
            b.title
        FROM chunks c
        JOIN belief b ON b.id = c.version_id
        WHERE c.embedding IS NOT NULL
          AND c.tenant_id = COALESCE(:tenant_id, c.tenant_id)
        ORDER BY c.embedding <=> CAST(:query_embedding AS vector), c.id
        LIMIT :cand_limit
    ),
    bm AS (
        SELECT
            c.id AS chunk_id,
            c.version_id,
            c.section,
            c.position,
            c.page,
            c.text,
            NULL::double precision AS vsim,
            ts_rank(c.tsv, (SELECT t FROM q)) AS frank,
            c.text_source,
            c.ocr_confidence,
            b.document_id,
            b.version_no,
            b.valid_from,
            b.valid_to,
            b.status,
            b.title
        FROM chunks c
        JOIN belief b ON b.id = c.version_id
        WHERE c.tsv @@ (SELECT t FROM q)
          AND c.tenant_id = COALESCE(:tenant_id, c.tenant_id)
        ORDER BY ts_rank(c.tsv, (SELECT t FROM q)) DESC, c.id
        LIMIT :cand_limit
    ),
    combined AS (
        SELECT
            chunk_id,
            version_id,
            section,
            position,
            page,
            text,
            MAX(vsim) AS vsim,
            MAX(frank) AS frank,
            text_source,
            ocr_confidence,
            document_id,
            version_no,
            valid_from,
            valid_to,
            status,
            title
        FROM (
            SELECT
                chunk_id, version_id, section, position, page, text,
                vsim, frank, text_source, ocr_confidence,
                document_id, version_no, valid_from, valid_to, status, title
            FROM vec
            UNION ALL
            SELECT
                chunk_id, version_id, section, position, page, text,
                vsim, frank, text_source, ocr_confidence,
                document_id, version_no, valid_from, valid_to, status, title
            FROM bm
        ) candidates
        GROUP BY
            chunk_id, version_id, section, position, page, text,
            text_source, ocr_confidence,
            document_id, version_no, valid_from, valid_to, status, title
    )
    SELECT
        combined.chunk_id,
        combined.version_id,
        combined.section,
        combined.position,
        combined.page,
        combined.text,
        COALESCE(
            COALESCE(
                combined.vsim,
                CASE WHEN fc.embedding IS NOT NULL
                     THEN 1 - (fc.embedding <=> CAST(:query_embedding AS vector))
                END
            ),
            0.0
        ) * :alpha + COALESCE(combined.frank, 0.0) * (1 - :alpha) AS score,
        combined.text_source,
        combined.ocr_confidence,
        combined.document_id,
        combined.version_no,
        combined.valid_from,
        combined.valid_to,
        combined.status,
        combined.title
    FROM combined
    LEFT JOIN chunks fc ON fc.id = combined.chunk_id
    ORDER BY score DESC NULLS LAST, combined.chunk_id
    LIMIT :limit
    """,
    ]
)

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

    Wraps any failure inside the search body (ranking SQL,
    enrichment), chained from the original exception. Deliberately
    NOT raised for: invalid `known_as_of` (plain `ValueError`, raised
    before the try block), "no results" (empty result), or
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

        Raises:
            ValueError: If `hybrid_alpha` is outside [0, 1] (it would
                invert the blend) or `top_k` is negative.
        """
        self.session = session
        # `is None`: an explicit 0 (BM25-only / no floor) is a valid value and
        # must not fall back to the settings default (falsy `or` bug).
        self.embedding_dim = embedding_dim if embedding_dim is not None else settings.embedding_dim
        self.top_k = top_k if top_k is not None else settings.retrieval_top_k
        self.min_score = min_score if min_score is not None else settings.retrieval_min_score
        self.hybrid_alpha = hybrid_alpha if hybrid_alpha is not None else settings.hybrid_alpha
        if not 0.0 <= self.hybrid_alpha <= 1.0:
            raise ValueError(f"hybrid_alpha must be in [0, 1], got {self.hybrid_alpha}")
        if not isinstance(self.top_k, int) or isinstance(self.top_k, bool) or self.top_k < 0:
            raise ValueError(f"top_k must be a non-negative int, got {self.top_k!r}")
        if not math.isfinite(self.min_score):
            raise ValueError(f"min_score must be finite, got {self.min_score!r}")

    async def search(
        self,
        query: str,
        as_of: date | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
        hybrid_alpha: float | None = None,
        known_as_of: datetime | None = None,
        query_embedding: list[float] | None = None,
        query_embedding_provided: bool = False,
    ) -> list[SearchResult]:
        """Search chunks valid at `as_of`, as believed at `known_as_of`.

        Pipeline: validate `known_as_of` -> rank chunks in the mode
        chosen by `hybrid_alpha` (each ranking query embeds the belief
        CTE in SQL, so no believed-valid version list is materialised
        in Python) -> if ranking found nothing, return `[]` without an
        enrichment query -> otherwise fetch provenance for only the
        versions behind the hits (`_get_versions_by_ids`) and enrich.
        Per-call knobs override instance defaults via `is not None`, so
        `hybrid_alpha=0` (BM25-only) and `min_score=0` are honoured.
        Embedding unavailability degrades by mode instead of failing
        (vector -> `[]`, hybrid -> BM25-only).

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
            query_embedding: Precomputed query vector (see
                `query_embedding_provided`); validated exactly like a
                freshly embedded one before use.
            query_embedding_provided: When True, `query_embedding` is
                used as-is (`None` = unavailable, degrade by mode)
                and NO embedding HTTP call is made. Routes embed via
                `embed_query` after releasing their pooled DB
                connection, so slow providers never pin pool capacity.

        Returns:
            `SearchResult`s ordered by the ranking SQL (score-ranked,
            not necessarily sorted after Python-side filtering/enrichment;
            enrichment preserves ranking order).

        Raises:
            ValueError: If `known_as_of` is naive or in the future, if
                `hybrid_alpha` is outside [0, 1], or if `top_k` is
                negative. Raised before the guarded body, so it is NOT
                wrapped.
            RetrievalError: On any failure inside ranking or
                enrichment (chained from the cause).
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
        if not 0.0 <= hybrid_alpha <= 1.0:
            raise ValueError(f"hybrid_alpha must be in [0, 1], got {hybrid_alpha}")
        if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 0:
            raise ValueError(f"top_k must be a non-negative int, got {top_k!r}")
        if not math.isfinite(min_score):
            raise ValueError(f"min_score must be finite, got {min_score!r}")

        try:
            if hybrid_alpha == 0:
                results = await self._bm25_search(query, as_of, known_at, top_k, min_score)
            elif hybrid_alpha == 1:
                results = await self._vector_search(
                    query,
                    as_of,
                    known_at,
                    top_k,
                    min_score,
                    query_embedding=query_embedding,
                    embedding_provided=query_embedding_provided,
                )
            else:
                results = await self._hybrid_search(
                    query,
                    as_of,
                    known_at,
                    top_k,
                    min_score,
                    hybrid_alpha,
                    query_embedding=query_embedding,
                    embedding_provided=query_embedding_provided,
                )

            if not results:
                logger.info(f"No results at {as_of}")
                return []

            # Enrich only the versions behind the returned hits, in
            # first-appearance (ranking) order, de-duplicated. Ranking
            # rows already carry provenance (folded into the SELECTs);
            # the by-ids query remains the fallback for rows without it.
            if all(r.get("document_id") is not None for r in results):
                by_version: dict[Any, tuple[Any, ...]] = {}
                for r in results:
                    by_version.setdefault(
                        r["version_id"],
                        (
                            r["version_id"],
                            r["document_id"],
                            r["version_no"],
                            r["valid_from"],
                            r["valid_to"],
                            r["status"],
                            r["document_title"],
                        ),
                    )
                versions = list(by_version.values())
            else:
                hit_version_ids = list(dict.fromkeys(r["version_id"] for r in results))
                versions = await self._get_versions_by_ids(hit_version_ids)

            return await self._enrich_results(results, versions)

        except Exception as e:
            logger.exception("Search failed")
            raise RetrievalError(f"Search failed: {e}") from e

    async def _get_valid_versions(
        self, as_of: date, known_at: datetime | None = None
    ) -> list[tuple[Any, ...]]:
        """Versions valid at `as_of`, as believed at `known_at` (tenant-scoped).

        The `belief` CTE first keeps only rows whose knowledge interval
        covers `known_at`, then computes `eff_valid_to` — the valid-time
        end *as believed then* — honouring the stored `valid_to` when
        either (a) a successor starting exactly at `valid_to` was
        already known at `known_at` (same document/tenant, knowledge
        interval covering `known_at`, not revoked) — without this a
        future-scheduled successor and its predecessor would both
        match `as_of` beyond the successor's start — or (b) no
        successor ever starts at `valid_to`, i.e. the end is an
        explicit expiry rather than a successor-derived cap (without
        this, an expiring document with no successor would match at
        every future `as_of`). Otherwise `NULL` (open-ended as
        believed then): a successor that only became known after
        `known_at` must not retroactively cap the row, which is what
        makes re-querying a past instant stable (ADR 0002).

        The shared `BELIEF_CTE` applies that logic (including the
        tenant filter, joined through `documents` inside `belief_raw`)
        and its `belief` stage requires `valid_from <= as_of <
        eff_valid_to` (end-exclusive) and excludes
        `status='revogada'`. This method is kept for compatibility
        (tests/benchmarks): `search` no longer calls it, instead
        embedding `BELIEF_CTE` in the ranking SQL. Rows are `(id,
        document_id, version_no, valid_from, valid_to, status, title)`
        — note `valid_to` here is the *stored* end; the effective end
        only gates selection. `_enrich_results` depends on these
        positional indices.

        Args:
            as_of: Valid-time date to test inclusion for.
            known_at: Knowledge-time instant; `None` means now (UTC).

        Returns:
            Believed-valid version rows ordered by `(document_id,
            version_no)`.
        """
        query = text(
            "".join(  # noqa: FLY002 - join (not f-string) keeps Bandit B608 clean
                [
                    "\n            WITH ",
                    BELIEF_CTE,
                    """
            SELECT
                id,
                document_id,
                version_no,
                valid_from,
                valid_to,
                status,
                title
            FROM belief
            ORDER BY document_id, version_no
        """,
                ]
            )
        )
        result = await self.session.execute(query, self._belief_params(as_of, known_at))
        return [tuple(r) for r in result.fetchall()]

    def _belief_params(self, as_of: date | None, known_at: datetime | None) -> dict[str, Any]:
        """Resolve the bind params shared by every belief-CTE query.

        Args:
            as_of: Valid-time date; `None` means today.
            known_at: Knowledge-time instant; `None` means now (UTC).

        Returns:
            `{"as_of": ..., "known_at": ..., "tenant_id": ...}` with the
            tenant taken from the session via `raw_tenant_params`
            (`None` when unscoped, making the `COALESCE` tenant clauses
            in `BELIEF_CTE` and the ranking queries no-ops).

        Raises:
            ValueError: If ``known_at`` is timezone-naive -- PostgreSQL
                would otherwise interpret it in the session timezone,
                silently shifting the belief instant. ``search()``
                validates first; private callers get the same guard.
        """
        resolved_known_at = known_at or datetime.now(UTC)
        if resolved_known_at.tzinfo is None:
            raise ValueError("known_at must be timezone-aware (UTC)")
        params: dict[str, Any] = {
            "as_of": as_of or date.today(),
            "known_at": resolved_known_at,
        }
        params.update(raw_tenant_params(self.session))
        return params

    async def _get_versions_by_ids(self, ids: list[int]) -> list[tuple[Any, ...]]:
        """Version rows for exactly `ids`, in `_get_valid_versions` shape.

        No belief filter is applied: callers only pass ids that came
        back from a belief-filtered ranking query, so re-checking
        belief here would be wasted work. The tenant clause is still
        applied (joined through `documents`, as in `BELIEF_CTE`) so a
        scoped session can never enrich hits with another tenant's
        provenance.

        Args:
            ids: `document_versions.id` values to fetch (`[]` -> `[]`
                without touching SQL).

        Returns:
            Rows `(id, document_id, version_no, valid_from, valid_to,
            status, title)` — the same tuple shape, and the same
            positional indices, as `_get_valid_versions`, so
            `_enrich_results` consumes them unchanged. Row order is
            unspecified; enrichment maps by id.
        """
        if not ids:
            return []

        query = text("""
            SELECT
                dv.id,
                dv.document_id,
                dv.version_no,
                dv.valid_from,
                dv.valid_to,
                dv.status,
                d.title
            FROM document_versions dv
            JOIN documents d ON d.id = dv.document_id
            WHERE dv.id = ANY(:ids)
              AND d.tenant_id = COALESCE(:tenant_id, d.tenant_id)
              AND dv.tenant_id = COALESCE(:tenant_id, dv.tenant_id)
        """)
        params: dict[str, Any] = {"ids": ids}
        params.update(raw_tenant_params(self.session))
        result = await self.session.execute(query, params)
        return [tuple(r) for r in result.fetchall()]

    @staticmethod
    def _rows_to_dicts(
        rows: Any, kind: str, min_score: float, *, skip_null_score: bool
    ) -> list[dict[str, Any]]:
        """Map ranking rows to result dicts (score is positional index 6).

        Provenance columns (indices 9-14), when present in the row,
        ride along as ``document_*``/``version_no``/... keys so search()
        can enrich without a second query; legacy 9-column rows (test
        fakes) simply omit them and search() falls back to
        `_get_versions_by_ids`.

        Args:
            rows: Fetched ranking rows.
            kind: Mode name stamped as ``type`` (surfaced as search_type).
            min_score: Score floor in the mode's units.
            skip_null_score: Hybrid skips NULL scores; BM25/vector keep
                the historical comparison (NULL raises TypeError, wrapped
                by search() as RetrievalError).

        Returns:
            Score-filtered result dicts in SQL order.
        """
        results: list[dict[str, Any]] = []
        for row in rows:
            score = row[6]
            if skip_null_score and score is None:
                continue
            if score >= min_score:
                result: dict[str, Any] = {
                    "chunk_id": row[0],
                    "version_id": row[1],
                    "section": row[2],
                    "position": row[3],
                    "page": row[4],
                    "text": row[5],
                    "score": float(score),
                    "text_source": row[7],
                    "ocr_confidence": row[8],
                    "type": kind,
                }
                if len(row) > 9:
                    result.update(
                        document_id=row[9],
                        version_no=row[10],
                        valid_from=row[11],
                        valid_to=row[12],
                        status=row[13],
                        document_title=row[14],
                    )
                results.append(result)
        return results

    async def _bm25_search(
        self,
        query: str,
        as_of: date | None = None,
        known_at: datetime | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
    ) -> list[dict[str, Any]]:
        """Rank with `ts_rank` over the Portuguese `tsv` column only.

        Needs no embedding, so this is also the degradation target for
        hybrid mode. Belief filtering happens inside `BM25_SQL` (the
        shared `BELIEF_CTE` joined on `c.version_id`), not via a
        Python-side version list. Rows at or above `min_score` are
        returned as dicts (see `_vector_search` for the shared dict
        contract) with `type="bm25"`; filtering happens after the SQL
        `LIMIT`.

        Args:
            query: Free text converted by `_build_tsquery`.
            as_of: Valid-time date for the belief CTE; `None` means
                today.
            known_at: Knowledge-time instant for the belief CTE;
                `None` means now (UTC).
            top_k: SQL row limit before score filtering; `None` means
                this retriever's `top_k`.
            min_score: Minimum `ts_rank` to keep; `None` means this
                retriever's `min_score` (explicit `0.0` is honoured).

        Returns:
            Score-filtered chunk dicts, best rank first (SQL order).
        """
        top_k = top_k if top_k is not None else self.top_k
        min_score = min_score if min_score is not None else self.min_score

        tsquery = self._build_tsquery(query)

        query_sql = text(BM25_SQL)

        params: dict[str, Any] = {
            "tsquery": tsquery,
            "limit": top_k,
        }
        params.update(self._belief_params(as_of, known_at))
        result = await self.session.execute(query_sql, params)
        rows = result.fetchall()

        return self._rows_to_dicts(rows, "bm25", min_score, skip_null_score=False)

    async def _vector_search(
        self,
        query: str,
        as_of: date | None = None,
        known_at: datetime | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
        query_embedding: list[float] | None = None,
        embedding_provided: bool = False,
    ) -> list[dict[str, Any]]:
        """Rank by pgvector cosine similarity (`VECTOR_SQL`).

        Degradation: returns `[]` (without touching SQL) when the query
        embedding is unavailable — Ollama failure or dimension mismatch
        (see `_get_embedding`). Only chunks with a non-NULL embedding
        participate (SQL-side), and belief filtering happens inside
        `VECTOR_SQL` (the shared `BELIEF_CTE` joined on
        `c.version_id`), not via a Python-side version list.

        The return-dict contract is shared by `_bm25_search` and
        `_hybrid_search`: keys `chunk_id`, `version_id`, `section`,
        `position`, `page`, `text`, `score`, `text_source`,
        `ocr_confidence`, and `type` (the mode name, later surfaced as
        `metadata["search_type"]`).

        Args:
            query: Text embedded via `_get_embedding`.
            as_of: Valid-time date for the belief CTE; `None` means
                today.
            known_at: Knowledge-time instant for the belief CTE;
                `None` means now (UTC).
            top_k: SQL row limit before score filtering; `None` means
                this retriever's `top_k`.
            min_score: Minimum cosine similarity to keep; `None` means
                this retriever's `min_score` (explicit `0.0` is
                honoured).
            query_embedding: Precomputed vector, used when
                `embedding_provided` (validated like a fresh embed).
            embedding_provided: Skip the internal embedding HTTP call
                and use `query_embedding` as-is (`None` = unavailable).

        Returns:
            Score-filtered chunk dicts in SQL similarity order.
        """
        top_k = top_k if top_k is not None else self.top_k
        min_score = min_score if min_score is not None else self.min_score

        vec = (
            self._validate_embedding(query_embedding)
            if embedding_provided
            else await self._get_embedding(query)
        )
        if not vec:
            return []

        query_sql = text(VECTOR_SQL)

        params: dict[str, Any] = {
            "query_embedding": str(vec),
            "limit": top_k,
        }
        params.update(self._belief_params(as_of, known_at))
        result = await self.session.execute(query_sql, params)
        rows = result.fetchall()

        return self._rows_to_dicts(rows, "vector", min_score, skip_null_score=False)

    async def _hybrid_search(
        self,
        query: str,
        as_of: date | None = None,
        known_at: datetime | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
        alpha: float | None = None,
        query_embedding: list[float] | None = None,
        embedding_provided: bool = False,
    ) -> list[dict[str, Any]]:
        """Rank with the blended score in `HYBRID_SQL`, or degrade to BM25.

        Blend: `alpha * cosine_similarity + (1 - alpha) * ts_rank`.
        `HYBRID_SQL` generates candidates in two branches — the
        `:cand_limit` nearest embedded chunks (`vec`, so an ivfflat KNN
        scan can serve it) and the top `:cand_limit` full-text matches
        (`bm`) — dedupes them, and blends both terms (a term a branch
        could not compute counts as 0.0, as in the former single-scan
        blend). Belief filtering happens inside `HYBRID_SQL` (the
        shared `BELIEF_CTE` joined on `c.version_id` in both branches),
        not via a Python-side version list. Degradation: when
        `_get_embedding` yields nothing, this delegates wholesale to
        `_bm25_search` with the same belief window and
        `top_k`/`min_score`, so hybrid callers still get keyword
        results during an Ollama outage.

        Args:
            query: Text both embedded and converted to a tsquery.
            as_of: Valid-time date for the belief CTE; `None` means
                today.
            known_at: Knowledge-time instant for the belief CTE;
                `None` means now (UTC).
            top_k: SQL row limit before score filtering; `None` means
                this retriever's `top_k`. Also drives `cand_limit`
                (`min(max(top_k * 10, 100), 1000)`).
            min_score: Minimum blended score to keep; `None` means
                this retriever's `min_score` (explicit `0.0` is
                honoured). Note the BM25 fallback applies the same
                numeric floor to `ts_rank`, whose scale differs from
                the blend's.
            alpha: Vector weight in (0, 1) excluding the pure modes,
                which `search` routes elsewhere; `None` means this
                retriever's `hybrid_alpha`.
            query_embedding: Precomputed vector, used when
                `embedding_provided` (validated like a fresh embed).
            embedding_provided: Skip the internal embedding HTTP call
                and use `query_embedding` as-is (`None` = unavailable,
                BM25 fallback).

        Returns:
            Score-filtered chunk dicts (`type="hybrid"`, or `"bm25"` on
            the fallback path), best score first.
        """
        top_k = top_k if top_k is not None else self.top_k
        min_score = min_score if min_score is not None else self.min_score
        alpha = alpha if alpha is not None else self.hybrid_alpha

        vec = (
            self._validate_embedding(query_embedding)
            if embedding_provided
            else await self._get_embedding(query)
        )
        tsquery = self._build_tsquery(query)

        if vec:
            query_sql = text(HYBRID_SQL)
            cand_limit = min(max(top_k * 10, 100), 1000)

            params: dict[str, Any] = {
                "query_embedding": str(vec),
                "tsquery": tsquery,
                "alpha": alpha,
                "limit": top_k,
                "cand_limit": cand_limit,
            }
            params.update(self._belief_params(as_of, known_at))
            result = await self.session.execute(query_sql, params)
        else:
            return await self._bm25_search(query, as_of, known_at, top_k, min_score)

        rows = result.fetchall()

        # Defensive NULL-skip: blended score is COALESCE'd in SQL, so a
        # NULL here means a row-shape surprise — skip, don't crash.
        return self._rows_to_dicts(rows, "hybrid", min_score, skip_null_score=True)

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
        return self._validate_embedding(vec)

    def _validate_embedding(self, vec: list[float] | None) -> list[float] | None:
        """Validate a query vector before it reaches pgvector SQL.

        Args:
            vec: Freshly embedded or caller-precomputed vector.

        Returns:
            The vector unchanged when usable, else `None` (empty,
            wrong dimension vs this retriever's `embedding_dim`, or a
            bool/non-numeric/non-finite component — a NaN/Inf would
            reach the pgvector CAST and fail the whole search instead
            of degrading by mode).
        """
        if not vec:
            return None
        if len(vec) != self.embedding_dim:
            logger.warning(
                "Embedding dimension mismatch: got %s, expected %s",
                len(vec),
                self.embedding_dim,
            )
            return None
        if not all(
            isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
            for x in vec
        ):
            logger.warning("Embedding contains non-finite values; treating as unavailable")
            return None
        return vec

    async def embed_query(self, text_content: str) -> list[float] | None:
        """Embed query text via `_get_embedding` (route-facing).

        Routes call this after releasing their pooled DB connection
        (commit + RLS rebind), then hand the result to `search` via
        `query_embedding`/`query_embedding_provided=True`, so a slow
        embedding provider never pins pool capacity during HTTP waits.

        Args:
            text_content: Query text to embed.

        Returns:
            Validated embedding of exactly `embedding_dim` floats, or
            `None` when unavailable/unusable (same contract as
            `_get_embedding`).
        """
        return await self._get_embedding(text_content)

    def _build_tsquery(self, query: str) -> str:
        r"""Build a safe OR tsquery string from free-text `query`.

        Safety invariant: the returned string is a well-formed Portuguese
        `to_tsquery` operand built only from word characters and hyphens
        joined by ` | `. User input can therefore never inject tsquery
        operators (`&`, `|`, `!`, `<->`, `:*`, parentheses, quotes) or
        produce a syntax error: every token is split on characters
        outside `[^\w-]` (Unicode `\w`, so PT-PT accented letters are
        kept) and empty fragments are dropped — splitting (not deleting)
        keeps `"22,5"` from collapsing into the `"225"` lexeme. If nothing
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

        # Sanitize by SPLITTING on tsquery metachars, never by deleting
        # them: deletion merges numeric fragments across punctuation
        # ("22,5%" -> "225", colliding with the query "225";
        # "01/09/2024" -> one unmatchable lexeme), whereas splitting
        # mirrors how PostgreSQL tokenizes chunk text.
        # Tokenize keeping dot-decimals whole: PostgreSQL's parser types
        # "22.5" as ONE float lexeme, so splitting on the dot (or
        # deleting it) can never match chunk text. Commas and other
        # punctuation still split, mirroring PG tokenization.
        safe = [
            part for w in filtered_words for part in _TSQUERY_TOKEN_RE.findall(w) if part.strip("-")
        ]
        if not safe:
            safe = ["placeholder_no_match"]  # never produce empty/invalid tsquery
        return " | ".join(safe)

    async def _enrich_results(
        self,
        results: list[dict[str, Any]],
        valid_versions: list[tuple[Any, ...]],
    ) -> list[SearchResult]:
        """Join ranked chunk dicts back to their believed-valid versions.

        `valid_versions` rows are the tuples returned by
        `_get_versions_by_ids` (same shape as `_get_valid_versions`):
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
            valid_versions: Rows from `_get_versions_by_ids` (or
                `_get_valid_versions`) covering the hits' versions.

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

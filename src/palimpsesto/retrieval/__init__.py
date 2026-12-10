"""Temporal retrieval entry points.

Re-exports `TemporalRetriever` (bitemporal, tenant-scoped hybrid search over
document chunks), `SearchResult`, and `RetrievalError`. See
`palimpsesto.retrieval.temporal` for the belief-CTE semantics, the
BM25/vector/hybrid mode selection, and the degradation rule used when query
embeddings are unavailable.
"""

from palimpsesto.retrieval.temporal import RetrievalError, SearchResult, TemporalRetriever

__all__ = ["RetrievalError", "SearchResult", "TemporalRetriever"]

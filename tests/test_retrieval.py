"""Tests for retrieval engine."""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from palimpsesto.retrieval.temporal import (
    RetrievalError,
    SearchResult,
    TemporalRetriever,
)


class TestTemporalRetriever:
    """Tests for TemporalRetriever class."""

    def test_retriever_creation(self) -> None:
        """Test creating a TemporalRetriever."""
        mock_session = MagicMock()
        retriever = TemporalRetriever(session=mock_session)

        assert retriever.session == mock_session
        assert retriever.embedding_dim == 1024
        assert retriever.top_k == 10
        assert retriever.min_score == 0.3
        assert retriever.hybrid_alpha == 0.5

    def test_retriever_creation_with_custom_params(self) -> None:
        """Test creating a TemporalRetriever with custom parameters."""
        mock_session = MagicMock()
        retriever = TemporalRetriever(
            session=mock_session,
            embedding_dim=768,
            top_k=20,
            min_score=0.5,
            hybrid_alpha=0.7,
        )

        assert retriever.embedding_dim == 768
        assert retriever.top_k == 20
        assert retriever.min_score == 0.5
        assert retriever.hybrid_alpha == 0.7

    @pytest.mark.asyncio
    async def test_search_no_results(self) -> None:
        """Test search when no versions are valid at as_of date."""
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info
        mock_result = MagicMock()
        mock_result.fetchall.return_value = []
        mock_session.execute.return_value = mock_result

        retriever = TemporalRetriever(session=mock_session)
        results = await retriever.search(
            query="test query",
            as_of=date(2025, 3, 1),
        )

        assert results == []

    @pytest.mark.asyncio
    async def test_search_with_results(self) -> None:
        """Test search with results."""
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info

        # Mock valid versions
        mock_valid_versions = [
            (1, 1, 2, date(2024, 9, 1), date(2025, 8, 31), "vigente", "Test Document"),
        ]

        # Mock search results
        mock_search_results = [
            {
                "chunk_id": 1,
                "version_id": 1,
                "section": "Section 1",
                "position": 0,
                "page": 1,
                "text": "Test content",
                "score": 0.85,
                "type": "hybrid",
            },
        ]

        # Configure mock session
        mock_result = MagicMock()
        mock_result.fetchall.return_value = mock_valid_versions
        mock_result.scalar_one.return_value = mock_valid_versions
        mock_session.execute.return_value = mock_result

        # Mock the search method
        with patch.object(
            TemporalRetriever,
            "_hybrid_search",
            return_value=mock_search_results,
        ) as mock_search:
            mock_search.return_value = mock_search_results

            retriever = TemporalRetriever(session=mock_session)
            results = await retriever.search(
                query="test query",
                as_of=date(2025, 3, 1),
            )

            assert len(results) == 1
            assert results[0].chunk_id == 1
            assert results[0].document_title == "Test Document"
            assert results[0].score == 0.85

    @pytest.mark.asyncio
    async def test_search_bm25_only(self) -> None:
        """Test search with BM25 only (hybrid_alpha=0)."""
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info

        # Mock valid versions
        mock_valid_versions = [
            (1, 1, 2, date(2024, 9, 1), date(2025, 8, 31), "vigente", "Test Document"),
        ]

        # Mock search results
        mock_search_results = [
            {
                "chunk_id": 1,
                "version_id": 1,
                "section": "Section 1",
                "position": 0,
                "page": 1,
                "text": "Test content",
                "score": 0.85,
                "type": "bm25",
            },
        ]

        # Configure mock session
        mock_result = MagicMock()
        mock_result.fetchall.return_value = mock_valid_versions
        mock_session.execute.return_value = mock_result

        # Mock the search method
        with patch.object(
            TemporalRetriever,
            "_bm25_search",
            return_value=mock_search_results,
        ) as mock_search:
            mock_search.return_value = mock_search_results

            retriever = TemporalRetriever(session=mock_session)
            results = await retriever.search(
                query="test query",
                as_of=date(2025, 3, 1),
                hybrid_alpha=0,
            )

            assert len(results) == 1
            assert results[0].metadata["search_type"] == "bm25"

    @pytest.mark.asyncio
    async def test_search_vector_only(self) -> None:
        """Test search with vector only (hybrid_alpha=1)."""
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info

        # Mock valid versions
        mock_valid_versions = [
            (1, 1, 2, date(2024, 9, 1), date(2025, 8, 31), "vigente", "Test Document"),
        ]

        # Mock search results
        mock_search_results = [
            {
                "chunk_id": 1,
                "version_id": 1,
                "section": "Section 1",
                "position": 0,
                "page": 1,
                "text": "Test content",
                "score": 0.85,
                "type": "vector",
            },
        ]

        # Configure mock session
        mock_result = MagicMock()
        mock_result.fetchall.return_value = mock_valid_versions
        mock_session.execute.return_value = mock_result

        # Mock the search method
        with patch.object(
            TemporalRetriever,
            "_vector_search",
            return_value=mock_search_results,
        ) as mock_search:
            mock_search.return_value = mock_search_results

            retriever = TemporalRetriever(session=mock_session)
            results = await retriever.search(
                query="test query",
                as_of=date(2025, 3, 1),
                hybrid_alpha=1,
            )

            assert len(results) == 1
            assert results[0].metadata["search_type"] == "vector"

    @pytest.mark.asyncio
    async def test_search_error(self) -> None:
        """Test search when an error occurs."""
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info
        mock_session.execute.side_effect = Exception("Database error")

        retriever = TemporalRetriever(session=mock_session)

        with pytest.raises(RetrievalError):
            await retriever.search(
                query="test query",
                as_of=date(2025, 3, 1),
            )

    @pytest.mark.asyncio
    async def test_bm25_search_binds_version_ids(self) -> None:
        """Regression: BM25 SQL uses `= ANY(:version_ids)` — the bind must be passed.

        Commit 4d82ac6 converted the f-string `IN (...)` to a bound array but
        omitted `version_ids` from the execute params, so every BM25 query
        raised `InvalidRequestError` and search degraded to "no evidence".
        """
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info
        mock_result = MagicMock()
        mock_result.fetchall.return_value = []
        mock_session.execute.return_value = mock_result

        retriever = TemporalRetriever(session=mock_session)
        await retriever._bm25_search("férias", [1, 2], top_k=10, min_score=0.0)

        sql, params = mock_session.execute.call_args.args
        assert "ANY(:version_ids)" in str(sql)
        assert params["version_ids"] == [1, 2]

    @pytest.mark.asyncio
    async def test_get_valid_versions(self) -> None:
        """Test getting valid versions."""
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info

        # Mock result
        mock_result = MagicMock()
        mock_result.fetchall.return_value = [
            (1, 1, 2, date(2024, 9, 1), date(2025, 8, 31), "vigente", "Doc 1"),
            (2, 2, 1, date(2024, 1, 1), None, "vigente", "Doc 2"),
        ]

        mock_session.execute.return_value = mock_result

        retriever = TemporalRetriever(session=mock_session)
        result = await retriever._get_valid_versions(date(2025, 3, 1))

        assert len(result) == 2
        assert result[0][0] == 1  # version_id
        assert result[0][6] == "Doc 1"  # document_title

    @pytest.mark.asyncio
    async def test_get_embedding_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test getting embedding successfully."""
        # Fixture vector is 5-dim; align the configured dimension with it.
        monkeypatch.setattr("palimpsesto.config.settings.embedding_dim", 5)
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"embedding": [0.1, 0.2, 0.3, 0.4, 0.5]}
            mock_post.return_value = mock_response

            retriever = TemporalRetriever(session=AsyncMock())
            result = await retriever._get_embedding("test text")

            assert result == [0.1, 0.2, 0.3, 0.4, 0.5]

    @pytest.mark.asyncio
    async def test_get_embedding_uses_constructor_dim(self) -> None:
        """Explicit constructor dim wins over settings (discriminating).

        Settings dim stays at the 1024 default here: only the instance
        dim (5) can accept the 5-dim fixture vector.
        """
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"embedding": [0.1, 0.2, 0.3, 0.4, 0.5]}
            mock_post.return_value = mock_response

            retriever = TemporalRetriever(session=AsyncMock(), embedding_dim=5)
            result = await retriever._get_embedding("test text")

            assert result == [0.1, 0.2, 0.3, 0.4, 0.5]

    @pytest.mark.asyncio
    async def test_get_embedding_failure(self) -> None:
        """Test getting embedding when it fails."""
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_post.side_effect = Exception("Connection error")

            retriever = TemporalRetriever(session=AsyncMock())
            result = await retriever._get_embedding("test text")

            assert result is None

    def test_build_tsquery(self) -> None:
        """Test building tsquery from query text."""
        retriever = TemporalRetriever(session=MagicMock())

        # Simple query
        result = retriever._build_tsquery("vacation days")
        assert "vacation" in result
        assert "days" in result

        # Query with stop words
        result = retriever._build_tsquery("what are the vacation days")
        assert "vacation" in result
        assert "days" in result
        # Stop words should be removed
        assert "what" not in result
        assert "are" not in result
        assert "the" not in result

    @pytest.mark.asyncio
    async def test_enrich_results(self) -> None:
        """Test enriching search results with document info."""
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info

        # Mock valid versions
        valid_versions = [
            (1, 1, 2, date(2024, 9, 1), date(2025, 8, 31), "vigente", "Test Document"),
        ]

        # Mock search results
        search_results = [
            {
                "chunk_id": 1,
                "version_id": 1,
                "section": "Section 1",
                "position": 0,
                "page": 1,
                "text": "Test content",
                "score": 0.85,
                "type": "hybrid",
            },
        ]

        retriever = TemporalRetriever(session=mock_session)
        enriched = await retriever._enrich_results(search_results, valid_versions)

        assert len(enriched) == 1
        assert enriched[0].chunk_id == 1
        assert enriched[0].document_title == "Test Document"
        assert enriched[0].version_no == 2
        assert enriched[0].valid_from == date(2024, 9, 1)
        assert enriched[0].score == 0.85


class TestSearchResult:
    """Tests for SearchResult dataclass."""

    def test_search_result_creation(self) -> None:
        """Test creating a SearchResult."""
        result = SearchResult(
            chunk_id=1,
            document_id=1,
            document_title="Test Document",
            version_id=1,
            version_no=1,
            valid_from=date(2024, 9, 1),
            valid_to=date(2025, 8, 31),
            section="Section 1",
            position=0,
            page=1,
            text="Test content",
            score=0.85,
        )

        assert result.chunk_id == 1
        assert result.document_id == 1
        assert result.document_title == "Test Document"
        assert result.version_id == 1
        assert result.version_no == 1
        assert result.valid_from == date(2024, 9, 1)
        assert result.valid_to == date(2025, 8, 31)
        assert result.section == "Section 1"
        assert result.position == 0
        assert result.page == 1
        assert result.text == "Test content"
        assert result.score == 0.85
        assert result.metadata == {}

    def test_search_result_creation_with_metadata(self) -> None:
        """Test creating a SearchResult with metadata."""
        result = SearchResult(
            chunk_id=1,
            document_id=1,
            document_title="Test Document",
            version_id=1,
            version_no=1,
            valid_from=date(2024, 9, 1),
            valid_to=date(2025, 8, 31),
            section="Section 1",
            position=0,
            page=1,
            text="Test content",
            score=0.85,
            metadata={"search_type": "hybrid"},
        )

        assert result.metadata == {"search_type": "hybrid"}

    def test_search_result_creation_open_ended(self) -> None:
        """Test creating a SearchResult with open-ended validity."""
        result = SearchResult(
            chunk_id=1,
            document_id=1,
            document_title="Test Document",
            version_id=1,
            version_no=1,
            valid_from=date(2024, 9, 1),
            valid_to=None,
            section="Section 1",
            position=0,
            page=1,
            text="Test content",
            score=0.85,
        )

        assert result.valid_to is None


class TestRetrievalError:
    """Tests for RetrievalError exception."""

    def test_retrieval_error_creation(self) -> None:
        """Test creating a RetrievalError."""
        error = RetrievalError("Test error")

        assert str(error) == "Test error"
        assert isinstance(error, Exception)


def test_vector_and_hybrid_sql_bind_compiles() -> None:
    """Regression: `text()` must recognise `:query_embedding` (CAST, not `::`).

    `:param::vector` makes SQLAlchemy leave a literal `:` that asyncpg rejects.
    """
    from sqlalchemy.dialects import postgresql

    from palimpsesto.retrieval.temporal import HYBRID_SQL, VECTOR_SQL

    dialect = postgresql.asyncpg.dialect()
    from sqlalchemy import text as _text

    for sql in (VECTOR_SQL, HYBRID_SQL):
        statement = _text(sql)
        compiled = str(statement.compile(dialect=dialect))
        assert ":query_embedding" not in compiled, "unbound literal bind (:: cast bug)"
        assert ":version_ids" not in compiled
        assert statement._bindparams["query_embedding"] is not None


def test_retriever_honours_explicit_zero_knobs() -> None:
    """Regression: explicit 0 must not fall back to settings via falsy `or`."""
    from datetime import date

    from palimpsesto.retrieval.temporal import TemporalRetriever

    class _S:  # minimal non-DB session placeholder (constructor only)
        pass

    r = TemporalRetriever(_S(), min_score=0.0, hybrid_alpha=0.0, top_k=1)  # type: ignore[arg-type]
    assert r.min_score == 0.0
    assert r.hybrid_alpha == 0.0
    assert r.top_k == 1
    del date


def test_search_result_low_confidence_flag() -> None:
    """OCR confidence below the threshold marks the result for review."""
    base = {
        "chunk_id": 1,
        "document_id": 1,
        "document_title": "Doc",
        "version_id": 1,
        "version_no": 1,
        "valid_from": date(2024, 9, 1),
        "valid_to": None,
        "section": None,
        "position": 0,
        "page": None,
        "text": "x",
        "score": 0.5,
    }
    assert SearchResult(**base).low_confidence is False
    assert SearchResult(**base, ocr_confidence=0.9).low_confidence is False
    assert SearchResult(**base, ocr_confidence=0.5).low_confidence is True


class TestSearchBackendBodies:
    """Exercise the real BM25/vector/hybrid bodies (not patched away)."""

    @staticmethod
    def _session_with_rows(rows: list[tuple[Any, ...]]) -> AsyncMock:
        session = AsyncMock()
        session.info = {}
        result = MagicMock()
        result.fetchall.return_value = rows
        session.execute.return_value = result
        return session

    @staticmethod
    def _row(score: float) -> tuple[Any, ...]:
        return (1, 1, "S", 0, 1, "texto", score, "native", None)

    @pytest.mark.asyncio
    async def test_search_rejects_naive_and_future_known_as_of(self) -> None:
        retriever = TemporalRetriever(session=AsyncMock())
        with pytest.raises(ValueError, match="timezone-aware"):
            await retriever.search("q", known_as_of=__import__("datetime").datetime(2025, 1, 1))
        with pytest.raises(ValueError, match="future"):
            from datetime import UTC, datetime, timedelta

            await retriever.search("q", known_as_of=datetime.now(UTC) + timedelta(days=1))

    @pytest.mark.asyncio
    async def test_backends_without_version_ids_are_empty(self) -> None:
        retriever = TemporalRetriever(session=AsyncMock())
        assert await retriever._bm25_search("q", [], 5, 0.0) == []
        assert await retriever._vector_search("q", [], 5, 0.0) == []
        assert await retriever._hybrid_search("q", [], 5, 0.0, 0.5) == []

    @pytest.mark.asyncio
    async def test_bm25_filters_by_min_score(self) -> None:
        session = self._session_with_rows([self._row(0.9), self._row(0.1)])
        retriever = TemporalRetriever(session=session)
        results = await retriever._bm25_search("prazo dias", [1], 5, 0.5)
        assert len(results) == 1 and results[0]["type"] == "bm25"
        assert results[0]["score"] == 0.9

    @pytest.mark.asyncio
    async def test_vector_without_embedding_is_empty(self) -> None:
        retriever = TemporalRetriever(session=self._session_with_rows([]))
        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=None)):
            assert await retriever._vector_search("q", [1], 5, 0.0) == []

    @pytest.mark.asyncio
    async def test_vector_filters_by_min_score(self) -> None:
        retriever = TemporalRetriever(session=self._session_with_rows([self._row(0.8)]))
        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=[0.1, 0.2])):
            results = await retriever._vector_search("q", [1], 5, 0.5)
        assert len(results) == 1 and results[0]["type"] == "vector"

    @pytest.mark.asyncio
    async def test_hybrid_with_embedding_and_bm25_fallback(self) -> None:
        retriever = TemporalRetriever(session=self._session_with_rows([self._row(0.8)]))
        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=[0.1])):
            results = await retriever._hybrid_search("q", [1], 5, 0.5, 0.5)
        assert len(results) == 1 and results[0]["type"] == "hybrid"

        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=None)):
            fallback = await retriever._hybrid_search("q", [1], 5, 0.5, 0.5)
        assert len(fallback) == 1 and fallback[0]["type"] == "bm25"

    @pytest.mark.asyncio
    async def test_enrich_skips_unknown_version(self) -> None:
        retriever = TemporalRetriever(session=AsyncMock())
        results = [
            {
                "chunk_id": 1,
                "version_id": 99,
                "section": None,
                "position": 0,
                "page": None,
                "text": "x",
                "score": 0.5,
                "type": "bm25",
            }
        ]
        assert await retriever._enrich_results(results, []) == []

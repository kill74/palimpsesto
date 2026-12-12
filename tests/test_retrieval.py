"""Tests for retrieval engine."""

from __future__ import annotations

from datetime import UTC, date, datetime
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
        """Ranking finds nothing -> `[]` and no enrichment query runs."""
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info
        mock_result = MagicMock()
        mock_result.fetchall.return_value = []
        mock_session.execute.return_value = mock_result

        retriever = TemporalRetriever(session=mock_session)
        results = await retriever.search(
            query="test query",
            as_of=date(2025, 3, 1),
            hybrid_alpha=0,
        )

        assert results == []
        # Only the ranking query ran: empty hits skip enrichment entirely.
        assert mock_session.execute.await_count == 1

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
                hybrid_alpha=0,
            )

    @pytest.mark.asyncio
    async def test_bm25_search_uses_belief_cte_without_version_ids(self) -> None:
        """BM25 now filters by belief in SQL — no version-id array is bound.

        Formerly this bound `= ANY(:version_ids)` (commit 4d82ac6's missing
        bind made every BM25 query raise `InvalidRequestError`). The belief
        window (`as_of`/`known_at`) is bound instead and joined in SQL.
        """
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info
        mock_result = MagicMock()
        mock_result.fetchall.return_value = []
        mock_session.execute.return_value = mock_result

        retriever = TemporalRetriever(session=mock_session)
        known_at = datetime(2025, 3, 1, tzinfo=UTC)
        await retriever._bm25_search("férias", date(2025, 3, 1), known_at, top_k=10, min_score=0.0)

        sql, params = mock_session.execute.call_args.args
        assert "belief_raw AS" in str(sql)
        assert "JOIN belief b ON b.id = c.version_id" in str(sql)
        assert ":version_ids" not in str(sql)
        assert "version_ids" not in params
        assert params["as_of"] == date(2025, 3, 1)
        assert params["known_at"] == known_at
        assert params["tenant_id"] is None
        assert params["limit"] == 10

    @pytest.mark.asyncio
    async def test_bm25_rows_carry_folded_provenance(self) -> None:
        """15-column ranking rows map provenance keys onto result dicts."""
        mock_session = AsyncMock()
        mock_session.info = {}
        mock_result = MagicMock()
        mock_result.fetchall.return_value = [
            (
                11,
                7,
                "S",
                0,
                1,
                "hit text",
                0.9,
                "native",
                None,
                70,
                2,
                date(2025, 1, 1),
                None,
                "vigente",
                "Doc Seven",
            ),
        ]
        mock_session.execute.return_value = mock_result
        retriever = TemporalRetriever(session=mock_session)
        results = await retriever._bm25_search("férias", top_k=5, min_score=0.0)
        assert results[0]["document_id"] == 70
        assert results[0]["version_no"] == 2
        assert results[0]["document_title"] == "Doc Seven"
        assert results[0]["valid_from"] == date(2025, 1, 1)

    @pytest.mark.asyncio
    async def test_search_folded_provenance_skips_enrichment_query(self) -> None:
        """Hits carrying provenance enrich without `_get_versions_by_ids`."""
        mock_session = AsyncMock()
        mock_session.info = {}
        hit = {
            "chunk_id": 11,
            "version_id": 7,
            "section": "S",
            "position": 0,
            "page": 1,
            "text": "hit text",
            "score": 0.9,
            "type": "bm25",
            "document_id": 70,
            "version_no": 2,
            "valid_from": date(2025, 1, 1),
            "valid_to": None,
            "status": "vigente",
            "document_title": "Doc Seven",
        }
        retriever = TemporalRetriever(session=mock_session)
        with (
            patch.object(TemporalRetriever, "_bm25_search", new=AsyncMock(return_value=[hit])),
            patch.object(
                TemporalRetriever, "_get_versions_by_ids", new=AsyncMock(return_value=[])
            ) as mock_by_ids,
        ):
            results = await retriever.search(query="férias", hybrid_alpha=0)
        mock_by_ids.assert_not_awaited()
        assert len(results) == 1
        assert results[0].document_title == "Doc Seven"
        assert results[0].document_id == 70
        assert results[0].version_no == 2

    @pytest.mark.asyncio
    async def test_search_provided_embedding_skips_embed_http(self) -> None:
        """Vector mode with a precomputed vector never calls `_get_embedding`."""
        mock_session = AsyncMock()
        mock_session.info = {}
        mock_result = MagicMock()
        mock_result.fetchall.return_value = []
        mock_session.execute.return_value = mock_result
        retriever = TemporalRetriever(session=mock_session)
        with patch.object(
            TemporalRetriever, "_get_embedding", new=AsyncMock(return_value=[9.9])
        ) as mock_embed:
            results = await retriever.search(
                "férias",
                hybrid_alpha=1,
                query_embedding=[0.1] * 1024,
                query_embedding_provided=True,
            )
        mock_embed.assert_not_awaited()
        assert results == []
        assert mock_session.execute.await_count == 1

    @pytest.mark.asyncio
    async def test_search_provided_none_hybrid_degrades_without_http(self) -> None:
        """Precomputed-unavailable (None) hybrid falls back to BM25, no HTTP."""
        mock_session = AsyncMock()
        retriever = TemporalRetriever(session=mock_session)
        with (
            patch.object(
                TemporalRetriever, "_get_embedding", new=AsyncMock(return_value=[9.9])
            ) as mock_embed,
            patch.object(
                TemporalRetriever, "_bm25_search", new=AsyncMock(return_value=[])
            ) as mock_bm25,
        ):
            results = await retriever.search(
                "férias",
                hybrid_alpha=0.5,
                query_embedding=None,
                query_embedding_provided=True,
            )
        mock_embed.assert_not_awaited()
        mock_bm25.assert_awaited_once()
        assert results == []

    @pytest.mark.asyncio
    async def test_search_provided_wrong_dim_vector_returns_empty(self) -> None:
        """Precomputed vectors are validated like fresh embeds (dim check)."""
        mock_session = AsyncMock()
        mock_session.info = {}
        retriever = TemporalRetriever(session=mock_session)
        with patch.object(
            TemporalRetriever, "_get_embedding", new=AsyncMock(return_value=[9.9])
        ) as mock_embed:
            results = await retriever.search(
                "férias",
                hybrid_alpha=1,
                query_embedding=[0.1, 0.2],
                query_embedding_provided=True,
            )
        mock_embed.assert_not_awaited()
        mock_session.execute.assert_not_awaited()
        assert results == []

    @pytest.mark.asyncio
    async def test_embed_query_delegates_to_get_embedding(self) -> None:
        retriever = TemporalRetriever(session=AsyncMock())
        with patch.object(
            TemporalRetriever, "_get_embedding", new=AsyncMock(return_value=[1.0])
        ) as mock_get:
            assert await retriever.embed_query("férias") == [1.0]
        mock_get.assert_awaited_once_with("férias")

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
    async def test_search_enriches_only_returned_ids_without_valid_versions(self) -> None:
        """`search` must not materialise every valid version.

        Ranking is mocked to return hits on versions 7 (twice) and 9; the
        only session query must be the enrichment fetch bound to exactly
        those ids (de-duplicated, ranking order), and `_get_valid_versions`
        must never be called.
        """
        mock_session = AsyncMock()
        mock_session.info = {}  # real dict: raw_tenant_params reads session.info
        enrich_rows = [
            (7, 70, 1, date(2024, 1, 1), None, "vigente", "Doc Seven"),
            (9, 90, 3, date(2024, 6, 1), None, "vigente", "Doc Nine"),
        ]
        mock_result = MagicMock()
        mock_result.fetchall.return_value = enrich_rows
        mock_session.execute.return_value = mock_result

        def _hit(chunk_id: int, version_id: int) -> dict[str, Any]:
            return {
                "chunk_id": chunk_id,
                "version_id": version_id,
                "section": "S",
                "position": chunk_id,
                "page": 1,
                "text": f"hit {chunk_id}",
                "score": 0.9,
                "type": "bm25",
            }

        hits = [_hit(1, 7), _hit(2, 7), _hit(3, 9)]
        retriever = TemporalRetriever(session=mock_session)
        known_at = datetime(2025, 3, 1, tzinfo=UTC)
        with (
            patch.object(
                TemporalRetriever, "_bm25_search", new=AsyncMock(return_value=hits)
            ) as mock_bm25,
            patch.object(
                TemporalRetriever, "_get_valid_versions", new=AsyncMock(return_value=[])
            ) as mock_valid,
        ):
            results = await retriever.search(
                query="férias",
                as_of=date(2025, 3, 1),
                hybrid_alpha=0,
                known_as_of=known_at,
            )

        assert len(results) == 3
        assert [r.document_title for r in results] == ["Doc Seven", "Doc Seven", "Doc Nine"]
        mock_valid.assert_not_awaited()
        # Ranking received the belief window, not a version-id list.
        rank_args = mock_bm25.await_args.args
        assert rank_args[0] == "férias"
        assert rank_args[1] == date(2025, 3, 1)
        assert rank_args[2] == known_at
        # The sole session query is enrichment, bound to hit ids only.
        assert mock_session.execute.await_count == 1
        sql, params = mock_session.execute.call_args.args
        assert "ANY(:ids)" in str(sql)
        assert params["ids"] == [7, 9]

    @pytest.mark.asyncio
    async def test_search_empty_ranking_skips_enrichment(self) -> None:
        """No hits -> `[]` with no enrichment (or valid-version) query."""
        mock_session = AsyncMock()
        mock_session.info = {}
        retriever = TemporalRetriever(session=mock_session)
        with (
            patch.object(TemporalRetriever, "_bm25_search", new=AsyncMock(return_value=[])),
            patch.object(
                TemporalRetriever, "_get_valid_versions", new=AsyncMock(return_value=[])
            ) as mock_valid,
            patch.object(
                TemporalRetriever, "_get_versions_by_ids", new=AsyncMock(return_value=[])
            ) as mock_by_ids,
        ):
            results = await retriever.search(query="férias", as_of=date(2025, 3, 1), hybrid_alpha=0)

        assert results == []
        mock_valid.assert_not_awaited()
        mock_by_ids.assert_not_awaited()
        mock_session.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_get_versions_by_ids(self) -> None:
        """Enrichment fetch binds exactly the requested ids, tenant-scoped."""
        mock_session = AsyncMock()
        mock_session.info = {}
        mock_result = MagicMock()
        mock_result.fetchall.return_value = [
            (7, 70, 1, date(2024, 1, 1), None, "vigente", "Doc Seven"),
        ]
        mock_session.execute.return_value = mock_result

        retriever = TemporalRetriever(session=mock_session)
        rows = await retriever._get_versions_by_ids([7, 9])

        assert rows[0][6] == "Doc Seven"
        sql, params = mock_session.execute.call_args.args
        assert "dv.id = ANY(:ids)" in str(sql)
        assert "JOIN documents d ON d.id = dv.document_id" in str(sql)
        assert "d.tenant_id = COALESCE(:tenant_id, d.tenant_id)" in str(sql)
        assert params["ids"] == [7, 9]

        mock_session.execute.reset_mock()
        assert await retriever._get_versions_by_ids([]) == []
        mock_session.execute.assert_not_awaited()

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


def test_ranking_sql_embeds_belief_cte_without_version_ids() -> None:
    """Ranking SQL filters by the shared belief CTE, never a version array."""
    from palimpsesto.retrieval.temporal import (
        BELIEF_CTE,
        BM25_SQL,
        HYBRID_SQL,
        VECTOR_SQL,
    )

    # The shared fragment: knowledge window + eff_valid_to successor cap
    # (verbatim semantics) + tenant filter inside the CTE.
    assert "belief_raw AS" in BELIEF_CTE
    assert "belief AS" in BELIEF_CTE
    assert "JOIN documents d ON d.id = dv.document_id" in BELIEF_CTE
    assert "d.tenant_id = COALESCE(:tenant_id, d.tenant_id)" in BELIEF_CTE
    assert "s.valid_from = dv.valid_to" in BELIEF_CTE
    assert "s.known_from <= :known_at" in BELIEF_CTE
    assert "eff_valid_to" in BELIEF_CTE
    assert "valid_from <= :as_of" in BELIEF_CTE
    assert "status != 'revogada'" in BELIEF_CTE

    for sql in (BM25_SQL, VECTOR_SQL, HYBRID_SQL):
        assert "belief_raw AS" in sql
        assert "JOIN belief b ON b.id = c.version_id" in sql
        assert ":version_ids" not in sql
        assert "c.tenant_id = COALESCE(:tenant_id, c.tenant_id)" in sql

    # Positional contract on the outer SELECT of each ranking query:
    # chunk id first, then version, section, position, page and text
    # ahead of the score, so `row[6]` stays the score.
    cases = [
        (
            BM25_SQL,
            ["c.id,", "c.version_id,", "c.section,", "c.position,", "c.page,", "c.text,"],
            "AS rank,",
        ),
        (
            VECTOR_SQL,
            ["c.id,", "c.version_id,", "c.section,", "c.position,", "c.page,", "c.text,"],
            "AS similarity,",
        ),
        (
            HYBRID_SQL,
            ["chunk_id,", "version_id,", "section,", "position,", "page,", "text,"],
            "AS score,",
        ),
    ]
    for sql, names, score_alias in cases:
        outer = sql[sql.rindex("\n    SELECT\n") :]
        positions = [outer.index(name) for name in names]
        assert positions == sorted(positions)
        assert outer.index(score_alias) > positions[-1]


def test_hybrid_sql_two_branch_structure() -> None:
    """Hybrid: vec + bm branches, UNION ALL dedupe, COALESCE blend."""
    from palimpsesto.retrieval.temporal import HYBRID_SQL

    assert "vec AS" in HYBRID_SQL
    assert "bm AS" in HYBRID_SQL
    assert "combined AS" in HYBRID_SQL
    assert HYBRID_SQL.count("LIMIT :cand_limit") == 2
    assert "ORDER BY c.embedding <=> CAST(:query_embedding AS vector)" in HYBRID_SQL
    assert "ORDER BY ts_rank(c.tsv, (SELECT t FROM q)) DESC" in HYBRID_SQL
    assert "LEFT JOIN chunks fc ON fc.id = combined.chunk_id" in HYBRID_SQL
    assert "UNION ALL" in HYBRID_SQL
    assert "MAX(vsim) AS vsim" in HYBRID_SQL
    assert "MAX(frank) AS frank" in HYBRID_SQL
    assert "GROUP BY" in HYBRID_SQL
    assert ") * :alpha + COALESCE(combined.frank, 0.0) * (1 - :alpha) AS score" in HYBRID_SQL
    assert "CASE WHEN fc.embedding IS NOT NULL" in HYBRID_SQL
    assert "COALESCE(combined.frank, 0.0) * (1 - :alpha) AS score" in HYBRID_SQL
    assert "ORDER BY score DESC NULLS LAST" in HYBRID_SQL


def test_vector_and_hybrid_sql_bind_compiles() -> None:
    """Regression: `text()` must recognise `:query_embedding` (CAST, not `::`).

    `:param::vector` makes SQLAlchemy leave a literal `:` that asyncpg rejects.
    """
    from sqlalchemy.dialects import postgresql

    from palimpsesto.retrieval.temporal import BM25_SQL, HYBRID_SQL, VECTOR_SQL

    dialect = postgresql.asyncpg.dialect()
    from sqlalchemy import text as _text

    for sql in (VECTOR_SQL, HYBRID_SQL):
        statement = _text(sql)
        compiled = str(statement.compile(dialect=dialect))
        assert ":query_embedding" not in compiled, "unbound literal bind (:: cast bug)"
        assert ":version_ids" not in compiled
        assert statement._bindparams["query_embedding"] is not None

    # Every ranking query binds the belief window; hybrid also binds the
    # per-branch candidate limit; none bind a version-id array any more.
    for sql in (BM25_SQL, VECTOR_SQL, HYBRID_SQL):
        statement = _text(sql)
        assert "version_ids" not in statement._bindparams
        for name in ("as_of", "known_at", "tenant_id", "limit"):
            assert statement._bindparams[name] is not None
    assert _text(HYBRID_SQL)._bindparams["cand_limit"] is not None
    assert _text(BM25_SQL)._bindparams["tsquery"] is not None
    assert _text(HYBRID_SQL)._bindparams["alpha"] is not None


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
    async def test_backends_return_empty_when_ranking_finds_nothing(self) -> None:
        """No version list any more: empty ranking rows -> `[]` per backend."""
        retriever = TemporalRetriever(session=self._session_with_rows([]))
        assert await retriever._bm25_search("q", top_k=5, min_score=0.0) == []
        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=[0.1])):
            assert await retriever._vector_search("q", top_k=5, min_score=0.0) == []
            assert await retriever._hybrid_search("q", top_k=5, min_score=0.0, alpha=0.5) == []

    @pytest.mark.asyncio
    async def test_bm25_filters_by_min_score(self) -> None:
        session = self._session_with_rows([self._row(0.9), self._row(0.1)])
        retriever = TemporalRetriever(session=session)
        results = await retriever._bm25_search(
            "prazo dias", date(2025, 3, 1), datetime(2025, 3, 1, tzinfo=UTC), 5, 0.5
        )
        assert len(results) == 1 and results[0]["type"] == "bm25"
        assert results[0]["score"] == 0.9
        _sql, params = session.execute.call_args.args
        assert "version_ids" not in params

    @pytest.mark.asyncio
    async def test_vector_without_embedding_is_empty(self) -> None:
        retriever = TemporalRetriever(session=self._session_with_rows([]))
        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=None)):
            assert await retriever._vector_search("q", top_k=5, min_score=0.0) == []

    @pytest.mark.asyncio
    async def test_vector_filters_by_min_score(self) -> None:
        session = self._session_with_rows([self._row(0.8)])
        retriever = TemporalRetriever(session=session)
        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=[0.1, 0.2])):
            results = await retriever._vector_search("q", top_k=5, min_score=0.5)
        assert len(results) == 1 and results[0]["type"] == "vector"
        _sql, params = session.execute.call_args.args
        assert "version_ids" not in params
        assert params["as_of"] == date.today()

    @pytest.mark.asyncio
    async def test_hybrid_with_embedding_and_bm25_fallback(self) -> None:
        session = self._session_with_rows([self._row(0.8)])
        retriever = TemporalRetriever(session=session)
        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=[0.1])):
            results = await retriever._hybrid_search("q", top_k=5, min_score=0.5, alpha=0.5)
        assert len(results) == 1 and results[0]["type"] == "hybrid"
        _sql, params = session.execute.call_args.args
        assert "version_ids" not in params
        # cand_limit = min(max(top_k * 10, 100), 1000): floor at top_k=5.
        assert params["cand_limit"] == 100

        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=None)):
            fallback = await retriever._hybrid_search("q", top_k=5, min_score=0.5, alpha=0.5)
        assert len(fallback) == 1 and fallback[0]["type"] == "bm25"

    @pytest.mark.asyncio
    async def test_hybrid_cand_limit_capped(self) -> None:
        """`cand_limit` is capped at 1000 for large `top_k`."""
        session = self._session_with_rows([])
        retriever = TemporalRetriever(session=session)
        with patch.object(retriever, "_get_embedding", new=AsyncMock(return_value=[0.1])):
            await retriever._hybrid_search("q", top_k=500, min_score=0.0, alpha=0.5)
        _sql, params = session.execute.call_args.args
        assert params["cand_limit"] == 1000
        assert params["limit"] == 500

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

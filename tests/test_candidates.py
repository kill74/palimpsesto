"""Unit tests for candidate generation/scoring (no real DB)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from palimpsesto.contradictions import candidates as candidates_mod
from palimpsesto.contradictions.candidates import (
    CandidateChunk,
    _get_vigent_chunks,
    _score_candidates,
    find_candidates,
)


def _chunk(chunk_id: int, doc_id: int, emb: list[float] | None, text: str = "x") -> CandidateChunk:
    return CandidateChunk(
        chunk_id=chunk_id,
        version_id=chunk_id,
        document_id=doc_id,
        document_title=f"Doc {doc_id}",
        version_no=1,
        section=None,
        page=None,
        text=text,
        embedding=emb,
    )


@pytest.fixture
def _patch_chunks(monkeypatch: pytest.MonkeyPatch) -> Any:
    def _install(chunks: list[CandidateChunk]) -> None:
        async def _fake(
            session: object, as_of: date, known_at: object = None
        ) -> list[CandidateChunk]:
            del session, as_of, known_at
            return chunks

        monkeypatch.setattr(candidates_mod, "_get_vigent_chunks", _fake)

    return _install


@pytest.mark.asyncio
async def test_find_candidates_excludes_same_document_and_filters(_patch_chunks) -> None:
    _patch_chunks(
        [
            _chunk(1, 10, [1.0, 0.0]),
            _chunk(2, 10, [1.0, 0.0]),  # same document -> excluded
            _chunk(3, 20, [0.9, 0.1]),
            _chunk(4, 30, [0.0, 1.0]),  # orthogonal -> below min_similarity
        ]
    )
    result = await find_candidates(object(), as_of=date(2025, 1, 1), min_similarity=0.5)  # type: ignore[arg-type]
    ids = {(p.chunk_a.chunk_id, p.chunk_b.chunk_id) for p in result.pairs}
    assert (1, 3) in ids
    assert all(a != b for a, b in ids)
    assert all(p.similarity is None or p.similarity >= 0.5 for p in result.pairs)
    assert [p.rank for p in result.pairs] == list(range(len(result.pairs)))


@pytest.mark.asyncio
async def test_find_candidates_top_k_and_max_pairs(_patch_chunks) -> None:
    chunks = [_chunk(1, 10, [1.0, 0.0])] + [
        _chunk(100 + i, 20 + i, [0.9, 0.1 * i]) for i in range(6)
    ]
    _patch_chunks(chunks)
    result = await find_candidates(
        object(),
        as_of=date(2025, 1, 1),
        min_similarity=0.0,
        top_k_per_chunk=2,
        max_pairs=3,  # type: ignore[arg-type]
    )
    assert len(result.pairs) == 3
    assert result.n_pairs_returned == 3
    assert result.n_pairs_considered >= 3


def test_blocked_scoring_tail_block_without_embeddings() -> None:
    """Blocked path: a 256-row block with no embeddings still scores.

    Rows past the first block are all unembedded, so the block-matmul
    branch is skipped (`valid_rows.any()` false) and their pairs stay
    unscorable (`None`) exactly like the python loop.
    """
    chunks = [_chunk(i + 1, 1000 + i, [1.0, 0.0]) for i in range(256)] + [
        _chunk(1000 + i, 2000 + i, None) for i in range(4)
    ]
    scored = _score_candidates(chunks, min_similarity=0.0, top_k_per_chunk=1)
    assert scored
    assert any(p.similarity is None and p.chunk_b.chunk_id >= 1000 for p in scored)
    assert any(p.chunk_a.chunk_id >= 1000 and p.similarity is None for p in scored)


def test_python_fallback_filters_below_min_similarity() -> None:
    """Mixed dimensions force the python loop; scorable lows are dropped."""
    chunks = [
        _chunk(1, 10, [1.0, 0.0]),
        _chunk(2, 20, [0.0, 1.0]),  # orthogonal to chunk 1 -> sim 0.0 < 0.5
        _chunk(3, 30, [1.0, 0.0, 0.0]),  # different dim -> python path, unscorable
    ]
    scored = _score_candidates(chunks, min_similarity=0.5, top_k_per_chunk=5)
    pairs = {(p.chunk_a.chunk_id, p.chunk_b.chunk_id) for p in scored}
    assert (1, 2) not in pairs
    assert (1, 3) in pairs  # unscorable pairs are kept with None


@pytest.mark.asyncio
async def test_find_candidates_without_embeddings_keeps_none(_patch_chunks) -> None:
    _patch_chunks([_chunk(1, 10, None), _chunk(2, 20, None)])
    result = await find_candidates(object(), as_of=date(2025, 1, 1))  # type: ignore[arg-type]
    assert len(result.pairs) == 1
    assert result.pairs[0].similarity is None


class _Row(list):
    pass


class _FakeResult:
    def __init__(self, rows: list[list[Any]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[Any]:
        return [_Row(r) for r in self._rows]


class _FakeSession:
    info = {"tenant_id": "benchmark"}

    def __init__(self, rows: list[list[Any]]) -> None:
        self._rows = rows

    async def execute(self, *_a: Any, **_k: Any) -> _FakeResult:
        return _FakeResult(self._rows)


@pytest.mark.asyncio
async def test_get_vigent_chunks_parses_embeddings() -> None:
    rows = [
        [1, 11, 10, "Doc A", 1, "s", 1, "t1", [0.1, 0.2]],
        [2, 12, 10, "Doc A", 2, "s", None, "t2", "[0.3, 0.4]"],
        [3, 13, 20, "Doc B", 1, None, None, "t3", "not-json"],
        [4, 14, 20, "Doc B", 2, None, None, "t4", None],
    ]
    chunks = await _get_vigent_chunks(_FakeSession(rows), date(2025, 1, 1))  # type: ignore[arg-type]
    assert [c.chunk_id for c in chunks] == [1, 2, 3, 4]
    assert chunks[0].embedding == [0.1, 0.2]
    assert chunks[1].embedding == [0.3, 0.4]
    assert chunks[2].embedding is None
    assert chunks[3].embedding is None

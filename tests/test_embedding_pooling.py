"""Embedding waits must not pin pooled DB connections (routes/search+ask).

The routes commit the still-empty read transaction BEFORE the
embedding HTTP call (releasing the pooled connection), embed via
`TemporalRetriever.embed_query`, rebind the transaction-local RLS
GUC, then hand the precomputed vector to `search`. These tests pin
that ordering with recording fakes, including 30 concurrent slow
embeds (the pool-exhaustion scenario from the perf audit).
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import pytest

from palimpsesto.api.routes import ask as ask_route
from palimpsesto.api.routes import search as search_route
from palimpsesto.api.schemas import AskRequest


class _FakeDB:
    """Minimal session double recording commit/rollback events."""

    def __init__(self, events: list[tuple[str, int]], tag: int) -> None:
        self.events = events
        self.tag = tag
        self.info: dict[str, Any] = {}

    async def commit(self) -> None:
        self.events.append(("commit", self.tag))

    async def rollback(self) -> None:
        self.events.append(("rollback", self.tag))

    async def execute(self, *_a: Any, **_k: Any) -> Any:
        self.events.append(("execute", self.tag))
        raise AssertionError("retriever fake must not execute SQL")


class _FakeRetriever:
    """Records embed/search calls; embed is artificially slow."""

    def __init__(
        self,
        events: list[tuple[str, int]],
        tag: int,
        *,
        hybrid_alpha: float = 0.5,
        embed_delay: float = 0.0,
        embed_exc: Exception | None = None,
    ) -> None:
        self.events = events
        self.tag = tag
        self.hybrid_alpha = hybrid_alpha
        self.embed_delay = embed_delay
        self.embed_exc = embed_exc
        self.search_kwargs: dict[str, Any] = {}
        self.embed_calls = 0

    async def embed_query(self, _text: str) -> list[float] | None:
        self.embed_calls += 1
        if self.embed_delay:
            await asyncio.sleep(self.embed_delay)
        self.events.append(("embed", self.tag))
        if self.embed_exc is not None:
            raise self.embed_exc
        return [0.1] * 1024

    async def search(self, **kwargs: Any) -> list[Any]:
        self.events.append(("search", self.tag))
        self.search_kwargs = kwargs
        return []


def _order(events: list[tuple[str, int]], tag: int) -> list[str]:
    """Event names recorded for one request tag, in order."""
    return [name for name, t in events if t == tag]


async def _call_search_route(db: _FakeDB, *, hybrid_alpha: float = 0.5) -> Any:
    return await search_route.search(
        q="férias",
        as_of=date(2025, 3, 1),
        top_k=10,
        min_score=0.3,
        hybrid_alpha=hybrid_alpha,
        known_as_of=None,
        db=db,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_search_route_releases_connection_before_embedding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, int]] = []
    retriever = _FakeRetriever(events, tag=0)
    monkeypatch.setattr(search_route, "TemporalRetriever", lambda **_kw: retriever)
    await _call_search_route(_FakeDB(events, tag=0))
    assert _order(events, 0) == ["commit", "embed", "search"]
    assert retriever.search_kwargs["query_embedding_provided"] is True
    assert retriever.search_kwargs["query_embedding"] == [0.1] * 1024


@pytest.mark.asyncio
async def test_search_route_bm25_only_skips_commit_and_embed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, int]] = []
    retriever = _FakeRetriever(events, tag=0)
    monkeypatch.setattr(search_route, "TemporalRetriever", lambda **_kw: retriever)
    await _call_search_route(_FakeDB(events, tag=0), hybrid_alpha=0.0)
    assert _order(events, 0) == ["search"]
    assert retriever.embed_calls == 0
    assert "query_embedding_provided" not in retriever.search_kwargs


@pytest.mark.asyncio
async def test_search_route_rebinds_even_when_embed_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, int]] = []
    retriever = _FakeRetriever(events, tag=0, embed_exc=RuntimeError("provider down"))
    monkeypatch.setattr(search_route, "TemporalRetriever", lambda **_kw: retriever)

    async def _fake_rebind(_db: Any) -> None:
        events.append(("rebind", 0))

    monkeypatch.setattr(search_route, "rebind_rls_tenant", _fake_rebind)
    with pytest.raises(RuntimeError, match="provider down"):
        await _call_search_route(_FakeDB(events, tag=0))
    assert _order(events, 0) == ["commit", "embed", "rebind"]


@pytest.mark.asyncio
async def test_thirty_concurrent_slow_embeds_release_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pool-exhaustion scenario: 30 slow embeds, every commit precedes its embed."""
    events: list[tuple[str, int]] = []
    retrievers: dict[int, _FakeRetriever] = {}

    def _factory(**kwargs: Any) -> _FakeRetriever:
        # The route builds one retriever per request; distinguish them by
        # creation order via a counter on the factory itself.
        tag = _factory.counter  # type: ignore[attr-defined]
        _factory.counter += 1  # type: ignore[attr-defined]
        retriever = _FakeRetriever(events, tag=tag, embed_delay=0.02)
        retrievers[tag] = retriever
        return retriever

    _factory.counter = 0  # type: ignore[attr-defined]
    monkeypatch.setattr(search_route, "TemporalRetriever", _factory)
    await asyncio.gather(*(_call_search_route(_FakeDB(events, tag=i)) for i in range(30)))
    # Tasks start in gather order and each commits before its first
    # suspension point (the embed sleep), so factory tag == DB tag.
    # Invariant per request: commit precedes embed in the merged log.
    for tag in range(30):
        names = _order(events, tag)
        assert names[0] == "commit", (tag, names)
        assert "embed" in names and names.index("commit") < names.index("embed")


@pytest.mark.asyncio
async def test_ask_route_releases_connection_before_embedding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, int]] = []
    retriever = _FakeRetriever(events, tag=7)
    monkeypatch.setattr(ask_route, "TemporalRetriever", lambda **_kw: retriever)
    response = await ask_route.ask(
        request=AskRequest(question="Quantos dias?"),
        db=_FakeDB(events, tag=7),  # type: ignore[arg-type]
    )
    assert response.confidence == "no_evidence"  # fake search returned [] -> early exit
    assert _order(events, 7) == ["commit", "embed", "search"]
    assert retriever.search_kwargs["query_embedding_provided"] is True

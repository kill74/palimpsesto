"""Unit tests for the /ask route with fake retriever/LLM/DB (no network)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from palimpsesto.api import main as main_module
from palimpsesto.api.routes import ask as ask_module
from palimpsesto.db.session import get_db
from palimpsesto.llm.client import LLMError, LLMResponse


def _result(
    chunk_id: int = 1,
    title: str = "Regulamento",
    version_no: int = 1,
    score: float = 0.9,
) -> SimpleNamespace:
    return SimpleNamespace(
        chunk_id=chunk_id,
        document_title=title,
        version_no=version_no,
        section="§1",
        page=2,
        valid_from=date(2024, 1, 1),
        valid_to=None,
        text="22 dias úteis de férias.",
        score=score,
    )


class _FakeRetriever:
    def __init__(
        self,
        results: list[Any],
        error: Exception | None = None,
        *,
        hybrid_alpha: float = 0.5,
    ) -> None:
        self.results = results
        self.error = error
        self.hybrid_alpha = hybrid_alpha
        self.embed_calls = 0
        self.search_kwargs: dict[str, Any] = {}

    async def embed_query(self, _text: str) -> list[float] | None:
        self.embed_calls += 1
        return None

    async def search(self, **kwargs: Any) -> list[Any]:
        self.search_kwargs = kwargs
        if self.error:
            raise self.error
        return self.results


class _FakeLLM:
    def __init__(self, text: str = "22 dias úteis.", error: Exception | None = None) -> None:
        self.text = text
        self.error = error

    async def generate(self, **_kwargs: Any) -> LLMResponse:
        if self.error:
            raise self.error
        return LLMResponse(text=self.text, model="fake")


class _FakeResult:
    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[Any]:
        return []


class _FakeDB:
    async def execute(self, *_args: Any, **_kwargs: Any) -> _FakeResult:
        return _FakeResult()

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.fixture
def client() -> Any:
    async def _db() -> Any:
        yield _FakeDB()

    main_module.app.dependency_overrides[get_db] = _db
    try:
        yield TestClient(main_module.app, raise_server_exceptions=False)
    finally:
        main_module.app.dependency_overrides.clear()


def _patch(monkeypatch: pytest.MonkeyPatch, retriever: Any, llm: Any) -> None:
    monkeypatch.setattr(ask_module, "TemporalRetriever", lambda **_kw: retriever)
    monkeypatch.setattr(ask_module, "OllamaClient", lambda: llm)


def test_ask_happy_path(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, _FakeRetriever([_result()]), _FakeLLM())
    response = client.post(
        "/ask", json={"question": "Quantos dias de férias?", "as_of": "2025-03-01"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "22 dias úteis."
    assert body["confidence"] == "high"
    assert body["sources"][0]["document"] == "Regulamento"
    assert body["metadata"]["num_results"] == 1


def test_ask_bm25_only_skips_embedding(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """hybrid_alpha=0 retriever: no embed call, no precomputed kwargs."""
    retriever = _FakeRetriever([_result()], hybrid_alpha=0.0)
    _patch(monkeypatch, retriever, _FakeLLM())
    body = client.post("/ask", json={"question": "x", "as_of": "2025-03-01"}).json()
    assert body["answer"] == "22 dias úteis."
    assert retriever.embed_calls == 0
    assert "query_embedding_provided" not in retriever.search_kwargs


def test_ask_no_results_is_no_evidence(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, _FakeRetriever([]), _FakeLLM())
    body = client.post("/ask", json={"question": "x", "as_of": "2025-03-01"}).json()
    assert body["confidence"] == "no_evidence"
    assert body["sources"] == []


def test_ask_multiple_versions_warns(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    results = [_result(chunk_id=1, version_no=1), _result(chunk_id=2, version_no=2)]
    _patch(monkeypatch, _FakeRetriever(results), _FakeLLM())
    body = client.post("/ask", json={"question": "x", "as_of": "2025-03-01"}).json()
    assert any(w["type"] == "multiple_versions" for w in body["warnings"])


def test_ask_llm_error_falls_back_to_excerpt(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, _FakeRetriever([_result()]), _FakeLLM(error=LLMError("down")))
    body = client.post("/ask", json={"question": "x", "as_of": "2025-03-01"}).json()
    assert "22 dias úteis de férias." in body["answer"]


def test_ask_low_score_is_low_confidence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, _FakeRetriever([_result(score=0.1)]), _FakeLLM())
    body = client.post("/ask", json={"question": "x", "as_of": "2025-03-01"}).json()
    assert body["confidence"] == "no_evidence"


@pytest.mark.asyncio
async def test_contradiction_warnings_extracts_rows_and_survives_error() -> None:
    status = SimpleNamespace(value="pendente")
    row = SimpleNamespace(id=7, status=status)

    class _RowResult:
        def scalars(self) -> _RowResult:
            return self

        def all(self) -> list[Any]:
            return [row]

    class _SavepointCM:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *_exc: object) -> None:
            return None

    class _DB:
        def begin_nested(self) -> _SavepointCM:
            return _SavepointCM()

        async def execute(self, *_a: Any, **_k: Any) -> _RowResult:
            return _RowResult()

    warnings = await ask_module._contradiction_warnings(_DB(), [1, 2])  # type: ignore[arg-type]
    assert warnings and warnings[0].contradiction_id == 7

    class _Boom:
        def begin_nested(self) -> _SavepointCM:
            return _SavepointCM()

        async def execute(self, *_a: Any, **_k: Any) -> None:
            raise RuntimeError("db down")

    assert await ask_module._contradiction_warnings(_Boom(), [1]) == []  # type: ignore[arg-type]
    assert await ask_module._contradiction_warnings(_DB(), []) == []  # type: ignore[arg-type]


def test_ask_router_registered() -> None:
    """The ask router is mounted under /ask."""
    assert ask_module.router.prefix == "/ask"
    assert ask_module.router.routes

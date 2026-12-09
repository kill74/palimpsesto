"""Supersedes route behaviour (DB-free, analyzer mocked)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fastapi import HTTPException

from palimpsesto.api.routes import supersedes

CANDIDATE = {
    "supersedes_id": 1,
    "superseded_by_id": 2,
    "similarity": 0.9,
    "older_version_no": 1,
    "newer_version_no": 2,
    "older_valid_from": date(2024, 1, 1),
    "newer_valid_from": date(2024, 2, 1),
}


class _Result:
    """Minimal SQLAlchemy result."""

    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value

    def scalars(self) -> _Result:
        return self

    def all(self) -> Any:
        return self.value


class _FakeDB:
    """Pops one canned result per execute()."""

    def __init__(self, results: list[_Result]) -> None:
        self.results = list(results)

    async def execute(self, _stmt: Any) -> _Result:
        return self.results.pop(0)


class _FakeAnalyzer:
    def __init__(self, _db: Any) -> None:
        pass

    async def find_supersedes_candidates(
        self, document_id: int, min_similarity: float
    ) -> list[dict[str, Any]]:
        del min_similarity
        return [{**CANDIDATE, "supersedes_id": document_id}]


async def test_document_not_found_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(supersedes, "TemporalAnalyzer", _FakeAnalyzer)
    with pytest.raises(HTTPException) as exc:
        await supersedes.get_supersedes_suggestions(
            document_id=9,
            min_similarity=0.5,
            db=_FakeDB([_Result(None)]),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 404


async def test_one_document_returns_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(supersedes, "TemporalAnalyzer", _FakeAnalyzer)
    response = await supersedes.get_supersedes_suggestions(
        document_id=9,
        min_similarity=0.5,
        db=_FakeDB([_Result(object())]),  # type: ignore[arg-type]
    )
    assert response.total == 1
    assert response.candidates[0].supersedes_id == 9


async def test_all_documents_loops_over_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(supersedes, "TemporalAnalyzer", _FakeAnalyzer)
    response = await supersedes.get_supersedes_suggestions(
        document_id=None,
        min_similarity=0.5,
        db=_FakeDB([_Result([1, 2])]),  # type: ignore[arg-type]
    )
    assert response.total == 2
    assert {c.supersedes_id for c in response.candidates} == {1, 2}


async def test_temporal_error_is_400(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Boom:
        def __init__(self, _db: Any) -> None:
            pass

        async def find_supersedes_candidates(self, **_kwargs: Any) -> list[dict[str, Any]]:
            raise supersedes.TemporalError("bad input")

    monkeypatch.setattr(supersedes, "TemporalAnalyzer", _Boom)
    with pytest.raises(HTTPException) as exc:
        await supersedes.get_supersedes_suggestions(
            document_id=1,
            min_similarity=0.5,
            db=_FakeDB([_Result(object())]),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 400


async def test_unexpected_error_is_generic_500(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Boom:
        def __init__(self, _db: Any) -> None:
            pass

        async def find_supersedes_candidates(self, **_kwargs: Any) -> list[dict[str, Any]]:
            raise RuntimeError("secret detail")

    monkeypatch.setattr(supersedes, "TemporalAnalyzer", _Boom)
    with pytest.raises(HTTPException) as exc:
        await supersedes.get_supersedes_suggestions(
            document_id=1,
            min_similarity=0.5,
            db=_FakeDB([_Result(object())]),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 500
    assert "secret detail" not in str(exc.value.detail)

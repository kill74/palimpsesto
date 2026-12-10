"""Unit tests for ContradictionService.scan (no DB, no NLI model)."""

from __future__ import annotations

from datetime import date

import pytest

from palimpsesto.contradictions import service as service_mod
from palimpsesto.contradictions.candidates import CandidateChunk, CandidatePair, CandidateResult
from palimpsesto.contradictions.service import ContradictionService
from palimpsesto.llm.nli import NLIResult


def _pair(text_a: str, text_b: str, similarity: float = 0.9) -> CandidatePair:
    return CandidatePair(
        chunk_a=CandidateChunk(1, 1, 1, "Doc A", 1, None, None, text_a),
        chunk_b=CandidateChunk(2, 2, 2, "Doc B", 1, None, None, text_b),
        similarity=similarity,
    )


class _FakeNLI:
    model = "fake-nli"

    def __init__(self, results: list[NLIResult]) -> None:
        self.results = results
        self.calls = 0

    async def predict_batch(self, pairs: list[tuple[str, str]]) -> list[NLIResult]:
        self.calls += 1
        return [self.results[i % len(self.results)] for i in range(len(pairs))]


def _patch_candidates(monkeypatch: pytest.MonkeyPatch, pairs: list[CandidatePair]) -> None:
    async def _fake(session: object, **kwargs: object) -> CandidateResult:
        del session, kwargs
        return CandidateResult(pairs=list(pairs), n_pairs_returned=len(pairs), n_chunks=2)

    monkeypatch.setattr(service_mod, "find_candidates", _fake)


@pytest.mark.asyncio
async def test_rules_only_numeric_conflict_without_nli(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_candidates(monkeypatch, [_pair("O prazo é 30 dias.", "O prazo é 60 dias.")])
    svc = ContradictionService(session=object(), nli=None)  # type: ignore[arg-type]
    result = await svc.scan(as_of=date(2025, 1, 1), mode="rules_only", persist=False)
    assert result.error is False
    assert result.n_contradictions == 1
    assert result.results[0].mode == "rules_only"
    assert result.n_pairs_evaluated == 0


@pytest.mark.asyncio
async def test_nli_unavailable_is_explicit_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_candidates(monkeypatch, [_pair("O gato dorme.", "O cão corre.")])
    nli = _FakeNLI([NLIResult(label="neutral", score=0.0, nli_status="unavailable")])
    svc = ContradictionService(session=object(), nli=nli)  # type: ignore[arg-type]
    result = await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", persist=False)
    assert result.error is True
    assert result.nli_status == "unavailable"
    assert result.n_contradictions == 0  # never counted as a clean zero
    assert result.results[0].nli_status == "unavailable"


@pytest.mark.asyncio
async def test_nli_none_is_explicit_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_candidates(monkeypatch, [_pair("a", "b")])
    svc = ContradictionService(session=object(), nli=None)  # type: ignore[arg-type]
    result = await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", persist=False)
    assert result.error is True and result.nli_status == "unavailable"


@pytest.mark.asyncio
async def test_threshold_change_recomputes_not_stale_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: the cache key includes threshold/mode/similarity."""
    _patch_candidates(monkeypatch, [_pair("O gato dorme.", "O cão corre.")])
    nli = _FakeNLI([NLIResult(label="contradiction", score=0.5)])
    svc = ContradictionService(session=object(), nli=nli)  # type: ignore[arg-type]
    low = await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", threshold=0.3, persist=False)
    high = await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", threshold=0.9, persist=False)
    assert low.n_contradictions == 1
    assert high.n_contradictions == 0  # would be 1 if the stale cache were reused
    assert nli.calls == 2


@pytest.mark.asyncio
async def test_same_params_are_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_candidates(monkeypatch, [_pair("O gato dorme.", "O cão corre.")])
    nli = _FakeNLI([NLIResult(label="neutral", score=0.1)])
    svc = ContradictionService(session=object(), nli=nli)  # type: ignore[arg-type]
    await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", persist=False)
    second = await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", persist=False)
    assert second.n_pairs_cached == 1
    assert nli.calls == 1


@pytest.mark.asyncio
async def test_hybrid_numeric_rule_wins_over_neutral_nli(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_candidates(monkeypatch, [_pair("O prazo é 30 dias.", "O prazo é 60 dias.")])
    nli = _FakeNLI([NLIResult(label="neutral", score=0.01)])
    svc = ContradictionService(session=object(), nli=nli)  # type: ignore[arg-type]
    result = await svc.scan(as_of=date(2025, 1, 1), mode="hybrid", threshold=0.7, persist=False)
    assert result.n_contradictions == 1
    assert "numeric_conflict" in result.results[0].signals


@pytest.mark.asyncio
async def test_no_candidates_returns_early(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_candidates(monkeypatch, [])
    svc = ContradictionService(session=object(), nli=None)  # type: ignore[arg-type]
    result = await svc.scan(as_of=date(2025, 1, 1), persist=False)
    assert result.results == [] and result.n_contradictions == 0


class _PersistSession:
    """Minimal session: records added rows and assigns ids."""

    def __init__(self, *, fails: bool = False) -> None:
        self.added: list[object] = []
        self.fails = fails

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        if self.fails:
            raise RuntimeError("flush failed")
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = 11

    def begin_nested(self) -> _BeginNested:
        return _BeginNested()

    async def execute(self, _stmt: object) -> _EmptyResult:
        return _EmptyResult()


class _BeginNested:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _EmptyResult:
    def scalars(self) -> _EmptyScalars:
        return _EmptyScalars()


class _EmptyScalars:
    def first(self) -> None:
        return None


@pytest.mark.asyncio
async def test_persist_records_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_candidates(monkeypatch, [_pair("O prazo é 30 dias.", "O prazo é 60 dias.")])
    session = _PersistSession()
    svc = ContradictionService(session=session, nli=None)  # type: ignore[arg-type]
    result = await svc.scan(as_of=date(2025, 1, 1), mode="rules_only", persist=True)
    assert result.persisted_ids == [11]
    assert len(session.added) == 1


@pytest.mark.asyncio
async def test_persist_failure_is_not_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_candidates(monkeypatch, [_pair("O prazo é 30 dias.", "O prazo é 60 dias.")])
    svc = ContradictionService(session=_PersistSession(fails=True), nli=None)  # type: ignore[arg-type]
    result = await svc.scan(as_of=date(2025, 1, 1), mode="rules_only", persist=True)
    assert result.persisted_ids == [] and result.n_contradictions == 1


class _ByTextNLI:
    """Contradiction iff the premise carries the ALPHA marker."""

    model = "fake-nli"

    async def predict_batch(self, pairs: list[tuple[str, str]]) -> list[NLIResult]:
        return [
            NLIResult(label="contradiction", score=0.99)
            if "ALPHA" in premise
            else NLIResult(label="neutral", score=0.0)
            for premise, _hypothesis in pairs
        ]


@pytest.mark.asyncio
async def test_duplicate_pair_does_not_misassign_nli_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: duplicate pair must not shift positional batch results.

    A repeated pair in one scan must not make the NEXT pair inherit the
    duplicate's NLI scores via positional `batch_results[bi]` consumption.
    """
    _patch_candidates(
        monkeypatch,
        [
            _pair("ALPHA one", "BETA one"),
            _pair("ALPHA one", "BETA one"),  # duplicate texts (boilerplate)
            _pair("GAMMA one", "DELTA one"),
        ],
    )
    svc = ContradictionService(session=object(), nli=_ByTextNLI())  # type: ignore[arg-type]
    result = await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", persist=False)
    assert result.results[0].is_contradiction is True
    assert result.results[1].is_contradiction is True  # served from cache
    assert result.results[2].is_contradiction is False  # its OWN neutral result
    assert result.n_contradictions == 2


@pytest.mark.asyncio
async def test_cache_evicts_oldest_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_candidates(
        monkeypatch, [_pair("O gato dorme.", "O cão corre."), _pair("A casa cai.", "O muro sobe.")]
    )
    nli = _FakeNLI([NLIResult(label="neutral", score=0.1)])
    svc = ContradictionService(session=object(), nli=nli)  # type: ignore[arg-type]
    svc._cache_maxsize = 1
    await svc.scan(as_of=date(2025, 1, 1), mode="nli_only", persist=False)
    assert len(svc._nli_cache) == 1

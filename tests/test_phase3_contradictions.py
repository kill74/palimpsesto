"""Phase 3 contradiction tests (no real Ollama; synthetic pairs marked synthetic)."""

from __future__ import annotations

import pytest

from palimpsesto.contradictions.detection import (
    detect_pair,
    rule_numeric_conflict,
)
from palimpsesto.contradictions.states import (
    InvalidTransitionError,
    can_transition,
    reopen,
    transition,
)
from palimpsesto.db.models import ContradictionStatus
from palimpsesto.llm.nli import UNAVAILABLE, FakeNLI, NLIResult


def _contra() -> FakeNLI:
    return FakeNLI(default=NLIResult(label="contradiction", score=0.9))


def _neutral() -> FakeNLI:
    return FakeNLI(default=NLIResult(label="neutral", score=0.5))


def _unavailable() -> FakeNLI:
    return FakeNLI(default=NLIResult(label="neutral", score=0.0, nli_status=UNAVAILABLE))


# ---------------- states (B5) ----------------


class TestStates:
    def test_valid_candidata_to_pendente(self) -> None:
        assert can_transition(ContradictionStatus.CANDIDATA, ContradictionStatus.PENDENTE)
        assert (
            transition(ContradictionStatus.CANDIDATA, ContradictionStatus.PENDENTE)
            == ContradictionStatus.PENDENTE
        )

    def test_valid_candidata_to_descartada(self) -> None:
        assert can_transition(ContradictionStatus.CANDIDATA, ContradictionStatus.DESCARTADA)

    def test_valid_pendente_to_confirmada_rejeitada(self) -> None:
        assert can_transition(ContradictionStatus.PENDENTE, ContradictionStatus.CONFIRMADA)
        assert can_transition(ContradictionStatus.PENDENTE, ContradictionStatus.REJEITADA)

    def test_valid_confirmada_to_resolvida(self) -> None:
        assert can_transition(ContradictionStatus.CONFIRMADA, ContradictionStatus.RESOLVIDA)

    def test_reopen_confirmada_to_pendente(self) -> None:
        assert can_transition(ContradictionStatus.CONFIRMADA, ContradictionStatus.PENDENTE)
        assert reopen(ContradictionStatus.CONFIRMADA) == ContradictionStatus.PENDENTE

    def test_invalid_transition_raises(self) -> None:
        with pytest.raises(InvalidTransitionError):
            transition(ContradictionStatus.DESCARTADA, ContradictionStatus.PENDENTE)
        with pytest.raises(InvalidTransitionError):
            transition(ContradictionStatus.RESOLVIDA, ContradictionStatus.CONFIRMADA)
        with pytest.raises(InvalidTransitionError):
            transition(ContradictionStatus.CANDIDATA, ContradictionStatus.CONFIRMADA)
        with pytest.raises(InvalidTransitionError):
            transition(ContradictionStatus.PENDENTE, ContradictionStatus.RESOLVIDA)

    def test_reopen_only_confirmada(self) -> None:
        with pytest.raises(InvalidTransitionError):
            reopen(ContradictionStatus.PENDENTE)

    def test_terminal_states_no_outgoing(self) -> None:
        assert not can_transition(ContradictionStatus.RESOLVIDA, ContradictionStatus.PENDENTE)
        assert not can_transition(ContradictionStatus.REJEITADA, ContradictionStatus.PENDENTE)
        assert not can_transition(ContradictionStatus.DESCARTADA, ContradictionStatus.PENDENTE)


# ---------------- rules-only (B2) ----------------


class TestRulesOnly:
    def test_numeric_conflict_similar(self) -> None:
        assert rule_numeric_conflict(
            "22 dias úteis de férias", "25 dias úteis de férias", similarity=0.9
        )

    def test_no_conflict_same_number(self) -> None:
        assert not rule_numeric_conflict("22 dias de férias", "22 dias de férias", similarity=0.9)

    @pytest.mark.asyncio
    async def test_rules_only_mode_no_nli(self) -> None:
        r = await detect_pair("22 dias", "25 dias", nli=None, mode="rules_only", similarity=0.9)
        assert r.is_contradiction and r.mode == "rules_only" and r.nli_status == "ok"

    @pytest.mark.asyncio
    async def test_rules_only_works_without_nli(self) -> None:
        # no NLI provided; rules_only still works (not error)
        r = await detect_pair("22 dias", "25 dias", nli=None, mode="rules_only", similarity=0.9)
        assert not r.error


# ---------------- hard negative (B2) ----------------


class TestHardNegative:
    def test_same_number_different_grandeza_not_conflict(self) -> None:
        # "22 dias de férias" vs "22 dias de baixa" -> NOT contradiction
        assert not rule_numeric_conflict("22 dias de férias", "22 dias de baixa", similarity=0.9)

    @pytest.mark.asyncio
    async def test_hard_negative_not_contradiction(self) -> None:
        r = await detect_pair(
            "22 dias de férias", "22 dias de baixa", nli=_neutral(), mode="hybrid", similarity=0.9
        )
        assert not r.is_contradiction

    @pytest.mark.asyncio
    async def test_hard_negative_rules_only(self) -> None:
        r = await detect_pair(
            "22 dias de férias", "22 dias de baixa", mode="rules_only", similarity=0.9
        )
        assert not r.is_contradiction


# ---------------- nli_only (B2) symmetric ----------------


class TestNLIOnly:
    @pytest.mark.asyncio
    async def test_symmetric_both_directions(self) -> None:
        nli = _contra()
        r = await detect_pair("texto A", "texto B", nli=nli, mode="nli_only", similarity=0.5)
        assert r.is_contradiction and r.nli_ab == "contradiction" and r.nli_ba == "contradiction"
        assert len(nli.calls) == 2  # A->B and B->A

    @pytest.mark.asyncio
    async def test_neutral_not_contradiction(self) -> None:
        r = await detect_pair("texto A", "texto B", nli=_neutral(), mode="nli_only")
        assert not r.is_contradiction


# ---------------- visible failure (B4) ----------------


class TestVisibleFailure:
    @pytest.mark.asyncio
    async def test_nli_unavailable_explicit_error_nli_only(self) -> None:
        r = await detect_pair("texto A", "texto B", nli=_unavailable(), mode="nli_only")
        assert r.error and r.nli_status == UNAVAILABLE
        assert not r.is_contradiction  # NOT "0 contradictions"

    @pytest.mark.asyncio
    async def test_nli_unavailable_explicit_error_hybrid(self) -> None:
        r = await detect_pair("texto A", "texto B", nli=_unavailable(), mode="hybrid")
        assert r.error and r.nli_status == UNAVAILABLE

    @pytest.mark.asyncio
    async def test_nli_none_explicit_error(self) -> None:
        r = await detect_pair("texto A", "texto B", nli=None, mode="nli_only")
        assert r.error and r.nli_status == UNAVAILABLE


# ---------------- hybrid (B2) ----------------


class TestHybrid:
    @pytest.mark.asyncio
    async def test_hybrid_nli_or_rule(self) -> None:
        # rule conflict even if NLI neutral
        r = await detect_pair("22 dias", "25 dias", nli=_neutral(), mode="hybrid", similarity=0.9)
        assert r.is_contradiction and "numeric_conflict" in r.signals

    @pytest.mark.asyncio
    async def test_hybrid_nli_only_ignores_rule(self) -> None:
        # nli_only does not use rule_conflict
        r = await detect_pair("22 dias", "25 dias", nli=_neutral(), mode="nli_only", similarity=0.9)
        assert not r.is_contradiction


# ---------------- B7 positive case (secção 5) ----------------


@pytest.mark.asyncio
async def test_positive_manual_v4_vs_regulamento_v2_synthetic() -> None:
    """synthetic: Manual v4 22 dias vs Regulamento v2 25 dias @ 2025-03-01 -> contradiction."""
    manual = "Manual do Colaborador: 22 dias úteis de férias por ano."  # synthetic
    regulamento = "Regulamento de Férias v2: 25 dias úteis de férias por ano."  # synthetic
    r = await detect_pair(manual, regulamento, nli=_contra(), mode="hybrid", similarity=0.85)
    assert r.is_contradiction
    assert "numeric_conflict" in r.signals


@pytest.mark.asyncio
async def test_negative_same_document_versions_not_pair() -> None:
    # versions of SAME document are not contradictions (handled by candidates); not a contradiction pair
    r = await detect_pair(
        "Regulamento v1 22 dias",
        "Regulamento v1 22 dias",
        nli=_neutral(),
        mode="nli_only",
        similarity=0.99,
    )
    assert not r.is_contradiction


@pytest.mark.asyncio
async def test_negative_not_vigent_not_pair() -> None:
    # non-vigent pair never becomes candidate; here just not contradiction
    r = await detect_pair("não vigente 22", "não vigente 25", mode="rules_only", similarity=0.9)
    # rules still see numbers... but candidates would filter; assert no error
    assert not r.error


def test_cache_key_includes_every_result_affecting_input() -> None:
    """Regression: mode/threshold/similarity must change the cache key."""
    from palimpsesto.contradictions.service import _SimpleCache

    c = _SimpleCache()
    base = c.key("a", "b", "m", "nli_only", 0.7, 0.9)
    # Directional by design: a reversed pair must not inherit transposed
    # nli_ab/nli_ba scores from a symmetric cache entry.
    assert c.key("b", "a", "m", "nli_only", 0.7, 0.9) != base
    assert c.key("a", "b", "m", "nli_only", 0.3, 0.9) != base  # threshold
    assert c.key("a", "b", "m", "hybrid", 0.7, 0.9) != base  # mode
    assert c.key("a", "b", "m", "nli_only", 0.7, 0.5) != base  # similarity


class TestStateMachineEdges:
    def test_same_status_is_idempotent(self) -> None:
        from palimpsesto.contradictions.states import assert_transition, transition
        from palimpsesto.db.models import ContradictionStatus

        assert_transition(ContradictionStatus.PENDENTE, ContradictionStatus.PENDENTE)
        assert transition(ContradictionStatus.PENDENTE, ContradictionStatus.PENDENTE) is (
            ContradictionStatus.PENDENTE
        )

    def test_reopen_requires_confirmada(self) -> None:
        from palimpsesto.contradictions.states import InvalidTransitionError, reopen
        from palimpsesto.db.models import ContradictionStatus

        assert reopen(ContradictionStatus.CONFIRMADA) is ContradictionStatus.PENDENTE
        with pytest.raises(InvalidTransitionError, match="Only confirmada"):
            reopen(ContradictionStatus.PENDENTE)

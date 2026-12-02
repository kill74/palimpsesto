"""Fase 2.x adversarial cases (no Ollama; deterministic + conservative)."""

from __future__ import annotations

import pytest

from palimpsesto.llm.nli import UNAVAILABLE, FakeNLI, NLIResult
from palimpsesto.temporal.classify import ChangeType, classify_change, signatures_differ


def _entail() -> FakeNLI:
    return FakeNLI(default=NLIResult(label="entailment", score=0.95))


def _unavailable() -> FakeNLI:
    return FakeNLI(default=NLIResult(label="neutral", score=0.0, nli_status=UNAVAILABLE))


@pytest.mark.asyncio
async def test_case_uteis_to_corridos_alterada() -> None:
    """22 dias úteis -> 22 dias corridos = alterada_no_significado (nº igual mas semântica diferente)."""
    assert signatures_differ("22 dias úteis", "22 dias corridos")
    r = await classify_change("22 dias úteis", "22 dias corridos", _entail())
    assert r.change_type == ChangeType.ALTERADA_NO_SIGNIFICADO


@pytest.mark.asyncio
async def test_case_negation_permitido() -> None:
    """é permitido -> não é permitido = alterada_no_significado (negação regex)."""
    assert signatures_differ("é permitido", "não é permitido")
    r = await classify_change("é permitido", "não é permitido", _entail())
    assert r.change_type == ChangeType.ALTERADA_NO_SIGNIFICADO


@pytest.mark.asyncio
async def test_case_ordinal_1o_to_primeiro_reformulated() -> None:
    """1º de janeiro -> primeiro de janeiro = reformulada_mesmo_significado."""
    assert not signatures_differ("1º de janeiro", "primeiro de janeiro")  # 1 == primeiro
    r = await classify_change("1º de janeiro", "primeiro de janeiro", _entail())
    assert r.change_type == ChangeType.REFORMULADA_MESMO_SIGNIFICADO


@pytest.mark.asyncio
async def test_nli_unavailable_conservative_not_neutral() -> None:
    """No regex decision + NLI unavailable -> alterada_no_significado + nli_available=false."""
    nli = _unavailable()
    r = await classify_change("texto A sem numeros", "texto B sem numeros", nli)
    assert r.change_type == ChangeType.ALTERADA_NO_SIGNIFICADO
    assert r.nli_available is False
    assert r.nli_status == "unavailable"
    assert r.nli_ab is None and r.nli_ba is None


@pytest.mark.asyncio
async def test_reformulated_requires_nli_available() -> None:
    """reformulada only if NLI answered entailment both ways."""
    r = await classify_change("A texto", "B texto", _unavailable())
    assert r.change_type != ChangeType.REFORMULADA_MESMO_SIGNIFICADO


def test_case_section_split_one_to_two_documented() -> None:
    """secção dividida em duas (1->N): NOT tracked as split; 1-aligned + added (1<->1)."""
    from palimpsesto.temporal.align import Section, align_sections

    old = [
        Section(title="A", text="Conteúdo combinado numa secção.", index=0, embedding=[1.0, 0.0])
    ]
    new = [
        Section(title="A", text="Conteúdo combinado.", index=0, embedding=[1.0, 0.0]),
        Section(title="A2", text="numa secção.", index=1, embedding=[0.9, 0.1]),
    ]
    matches = align_sections(old, new, min_similarity=0.3)
    aligned = [m for m in matches if m.status == "aligned"]
    added = [m for m in matches if m.status == "added"]
    assert len(aligned) <= 1  # one-to-one
    assert len(added) >= 1  # excess new -> added, NOT tracked as split

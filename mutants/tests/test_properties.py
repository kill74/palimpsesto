"""Property-based tests (hypothesis) for parsers, sanitizers and helpers."""

from __future__ import annotations

import unicodedata
from datetime import date
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
from scripts.data.miner import classify, sentences

from palimpsesto.retrieval.temporal import TemporalRetriever
from palimpsesto.temporal.align import _normalize_text
from palimpsesto.temporal.classify import (
    change_kind,
    extract_modalities,
    extract_numbers_and_dates,
)

TEXT = st.text(max_size=500)
MARKER_TEXT = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=300)


class _NoSession:
    pass


def _retriever() -> TemporalRetriever:
    return TemporalRetriever(_NoSession())  # type: ignore[arg-type]


@given(MARKER_TEXT)
@settings(max_examples=200, deadline=None)
def test_tsquery_never_empty_and_sanitized(query: str) -> None:
    """Any input yields a non-empty, operator-free tsquery (no injection)."""
    out = _retriever()._build_tsquery(query)
    assert out
    for token in out.split(" | "):
        assert token
        assert not any(ch in token for ch in "&|!():*'\\")


@given(TEXT)
@settings(max_examples=200, deadline=None)
def test_normalize_text_is_idempotent_nfc(text: str) -> None:
    once = _normalize_text(text)
    assert _normalize_text(once) == once
    assert unicodedata.is_normalized("NFC", once)


@given(TEXT)
@settings(max_examples=200, deadline=None)
def test_numeric_extraction_never_raises_and_is_deterministic(text: str) -> None:
    first = extract_numbers_and_dates(text)
    assert extract_numbers_and_dates(text) == first
    assert all(isinstance(t, str) for t in first)


@given(TEXT)
@settings(max_examples=200, deadline=None)
def test_sentences_never_raise_and_are_stripped(text: str) -> None:
    parts = sentences(text)
    assert all(p == p.strip() and p for p in parts)


@given(TEXT, TEXT)
@settings(max_examples=200, deadline=None)
def test_change_kind_total_and_monotone(old: str, new: str) -> None:
    """change_kind is total, and identical text is always `identical`."""
    assert change_kind(old, new) in {"identical", "cosmetic", "modified", "semantic_risk"}
    assert change_kind(old, old) == "identical"
    # a number change is never reported as identical/cosmetic
    assert change_kind(f"prazo {old} 10 dias", f"prazo {old} 20 dias") not in (
        "identical",
        "cosmetic",
    )


@given(TEXT)
@settings(max_examples=200, deadline=None)
def test_modalities_are_sorted_unique(text: str) -> None:
    mods = extract_modalities(text)
    assert mods == sorted(set(mods))


@given(st.text(alphabet="abc.!? \n", max_size=200))
@settings(max_examples=200, deadline=None)
def test_miner_classify_total(text: str) -> None:
    kind = classify(text, text)
    assert kind == "cosmetic"


@given(
    st.dates(min_value=date(1900, 1, 1), max_value=date(2100, 1, 1)),
    st.dates(min_value=date(1900, 1, 1), max_value=date(2100, 1, 1)),
)
@settings(max_examples=100, deadline=None)
def test_path_allow_root(a: date, b: date) -> None:
    """`_is_within_root` is a real prefix check (no `..` escape)."""
    from palimpsesto.api.routes.documents import _is_within_root

    root = Path("/srv/data")
    assert _is_within_root(root / "x" / f"{a.isoformat()}.md", root)
    assert _is_within_root(root, root)
    assert not _is_within_root(root / ".." / f"{b.isoformat()}", root)

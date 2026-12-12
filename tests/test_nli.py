"""Fase 2 tests: NLI classifier (no Ollama needed)."""

from __future__ import annotations

import pytest

from palimpsesto.llm.nli import (
    DEFAULT_FALLBACK_LABEL,
    FakeNLI,
    NLIResult,
    _parse_nli_json,
    aggregate_labels,
    normalize_label,
    split_sentences,
)


class TestNormalizeLabel:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("entailment", "entailment"),
            ("implicação", "entailment"),
            ("IMPLICACAO", "entailment"),
            ("contradiction", "contradiction"),
            ("contradição", "contradiction"),
            ("CONTRADICAO", "contradiction"),
            ("neutral", "neutral"),
            ("neutro", "neutral"),
            ("neutra", "neutral"),
            ("unknown", "neutral"),
            ("", "neutral"),
            (None, "neutral"),
            ("garbage", DEFAULT_FALLBACK_LABEL),
        ],
    )
    def test_normalize_label(self, raw, expected) -> None:
        assert normalize_label(raw) == expected


class TestSplitSentences:
    def test_empty(self) -> None:
        assert split_sentences("") == []
        assert split_sentences("   ") == []

    def test_single_sentence(self) -> None:
        assert split_sentences("Hello world.") == ["Hello world."]

    def test_multiple_sentences(self) -> None:
        # Greedy packing: short sentences coalesce into one chunk.
        out = split_sentences("One. Two. Three.")
        assert out == ["One. Two. Three."]

    def test_packing_respects_max_chars(self) -> None:
        out = split_sentences("One. Two. Three. Four.", max_chars=10)
        assert all(len(c) <= 10 for c in out)
        assert out == ["One. Two.", "Three.", "Four."] or len(out) >= 2

    def test_overlong_sentence_breaks_packing(self) -> None:
        out = split_sentences("Short. " + "X" * 50 + ". End.", max_chars=20)
        assert all(len(c) <= 20 for c in out)
        assert out[0] == "Short."

    def test_hard_wrap_long_sentence(self) -> None:
        long = "word " * 500  # no punctuation, very long
        chunks = split_sentences(long.strip(), max_chars=100)
        assert len(chunks) > 1
        assert all(len(c) <= 100 for c in chunks)

    def test_portuguese_sentences(self) -> None:
        out = split_sentences("Primeira frase. Segunda frase! Terceira?")
        # Packed into one chunk under the default 1000-char budget.
        assert out == ["Primeira frase. Segunda frase! Terceira?"]


class TestAggregateLabels:
    def test_empty(self) -> None:
        r = aggregate_labels([])
        assert r.label == DEFAULT_FALLBACK_LABEL

    def test_any_contradiction_wins(self) -> None:
        results = [
            NLIResult(label="entailment", score=0.9),
            NLIResult(label="contradiction", score=0.8),
        ]
        assert aggregate_labels(results).label == "contradiction"

    def test_all_entailment(self) -> None:
        results = [
            NLIResult(label="entailment", score=0.9),
            NLIResult(label="entailment", score=0.8),
        ]
        assert aggregate_labels(results).label == "entailment"

    def test_mixed_neutral(self) -> None:
        results = [NLIResult(label="entailment", score=0.9), NLIResult(label="neutral", score=0.5)]
        assert aggregate_labels(results).label == "neutral"

    def test_score_clamped(self) -> None:
        r = NLIResult(label="entailment", score=5.0)
        assert r.score == 1.0
        r2 = NLIResult(label="neutral", score=-1.0)
        assert r2.score == 0.0


class TestParseNLIJson:
    def test_clean_json(self) -> None:
        r = _parse_nli_json('{"label": "entailment", "score": 0.9}')
        assert r.label == "entailment"
        assert r.score == 0.9

    def test_json_in_noise(self) -> None:
        r = _parse_nli_json('Sure! {"label":"contradiction","score":0.8} done')
        assert r.label == "contradiction"
        assert r.score == 0.8

    def test_pt_labels(self) -> None:
        r = _parse_nli_json('{"label":"contradição","score":0.7}')
        assert r.label == "contradiction"

    def test_invalid_json_fallback(self) -> None:
        r = _parse_nli_json("not json at all")
        assert r.label in ("entailment", "contradiction", "neutral")

    def test_garbage_defaults_neutral(self) -> None:
        r = _parse_nli_json("~~~")
        assert r.label == DEFAULT_FALLBACK_LABEL


class TestFakeNLI:
    @pytest.mark.asyncio
    async def test_default_and_overrides(self) -> None:
        nli = FakeNLI(default=NLIResult(label="entailment", score=0.9))
        nli.results[("a", "b")] = NLIResult(label="contradiction", score=0.8)

        assert (await nli.predict("a", "b")).label == "contradiction"
        assert (await nli.predict("x", "y")).label == "entailment"
        assert nli.calls == [("a", "b"), ("x", "y")]

    @pytest.mark.asyncio
    async def test_predict_batch(self) -> None:
        nli = FakeNLI(default=NLIResult(label="neutral", score=0.0))
        out = await nli.predict_batch([("a", "b"), ("c", "d")])
        assert len(out) == 2

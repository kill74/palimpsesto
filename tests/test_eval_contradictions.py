"""Tests for eval_contradictions (tooling, synthetic; no real gold; B8 still blocked)."""

from __future__ import annotations

import pytest
from benchmark.eval_contradictions import (
    GoldPair,
    _split,
    accuracy_per_label,
    bootstrap_ci,
    pick_threshold,
    prf,
)


class TestMetrics:
    def test_prf_basic(self) -> None:
        p, r, f1 = prf(tp=5, fp=1, fn=1)
        assert p == 5 / 6 and r == 5 / 6 and abs(f1 - 5 / 6) < 1e-9

    def test_prf_na_no_cases(self) -> None:
        assert prf(0, 0, 0) == (None, None, None)  # N/A not 0.0

    def test_bootstrap_ci(self) -> None:
        gold = [True] * 10 + [False] * 10
        pred = [True] * 10 + [False] * 10
        ci = bootstrap_ci(gold, pred, iters=200, seed=42)
        assert ci["f1"][0] == 1.0 and ci["f1"][1] == 1.0

    def test_pick_threshold_on_dev(self) -> None:
        gold = [True, True, False, False]
        scores = [0.9, 0.8, 0.2, 0.1]
        t, f1 = pick_threshold(gold, scores)
        assert f1 == 1.0 and t <= 0.8

    def test_accuracy_per_label(self) -> None:
        gold = ["contradiction", "neutral", "contradiction", "entailment"]
        pred = ["contradiction", "neutral", "neutral", "neutral"]
        acc = accuracy_per_label(gold, pred)
        assert acc["contradiction"] == 0.5
        assert acc["neutral"] == 1.0
        assert acc["entailment"] is None or acc["entailment"] == 0.0

    def test_split_seed(self) -> None:
        pairs = [
            GoldPair(id=str(i), text_a="a", text_b="b", gold_label="neutral") for i in range(10)
        ]
        dev, test = _split(pairs, seed=42)
        assert len(dev) + len(test) == 10
        dev2, test2 = _split(pairs, seed=42)
        assert [p.id for p in dev] == [p.id for p in dev2]


@pytest.mark.asyncio
async def test_unavailable_nli_is_unverified_not_negative(tmp_path, monkeypatch) -> None:
    """NLI-unavailable pairs are excluded (None metrics), never a 0-contradiction."""
    import yaml
    from benchmark import eval_contradictions as ev

    pairs = [
        {
            "id": str(i),
            "text_a": "a",
            "text_b": "b",
            "gold_label": "neutral",
            "gold_contradiction": False,
        }
        for i in range(ev.MIN_GOLD_PAIRS)
    ]
    gold = tmp_path / "gold.yaml"
    gold.write_text(yaml.safe_dump({"version": 1, "pairs": pairs}), encoding="utf-8")

    async def _unavailable(*_a, **_k):
        return (False, 0.0, "neutral", False)  # nli_ok=False

    monkeypatch.setattr(ev, "_score_pair", _unavailable)
    report = await ev.evaluate(str(gold), nli_mode="fake")
    for mode in ev.MODES:
        test = report["modes"][mode]["test"]
        assert test["precision"] is None and test["f1"] is None
        assert report["modes"][mode]["n_test_scored"] == 0
        assert report["modes"][mode]["unverified_rate"] == 1.0

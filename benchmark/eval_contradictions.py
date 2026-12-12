"""Contradiction evaluation + calibration (Phase 3, B8).

BLOCKED until `benchmark/data/contradiction_gold.yaml` exists with >=40
manually annotated pairs. NO synthetic eval data is invented.

Pipeline (runs only when gold file is present):
- seed 42; DEV/TEST split.
- `contradiction_threshold` chosen by best F1 on DEV; reported on TEST;
  NEVER tuned on test.
- P/R/F1 per mode (nli_only / rules_only / hybrid) + per NLI model.
- 95% confidence intervals by BOOTSTRAP (seed 42).
- accuracy per label (contradiction / entailment / neutral).
- NLI unavailable = explicit error, never counted as 0-contradiction.

Usage:
    python benchmark/eval_contradictions.py [gold_path] [--nli real|fake] [--nli-model NAME]
"""

from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SEED = 42
MIN_GOLD_PAIRS = 40
DEV_FRACTION = 0.5
BOOTSTRAP_ITERS = 1000
CI_ALPHA = 0.05
MODES = ("nli_only", "rules_only", "hybrid")
LABELS = ("contradiction", "entailment", "neutral")
GOLD_PATH_DEFAULT = "benchmark/data/contradiction_gold.yaml"


@dataclass
class GoldPair:
    """A human-annotated contradiction pair (NOT synthetic eval data)."""

    id: str
    text_a: str
    text_b: str
    gold_label: str  # contradiction | entailment | neutral  (or gold_contradiction bool)
    similarity: float | None = None
    synthetic: bool = False

    @property
    def is_contradiction_gold(self) -> bool:
        """Whether the gold label is `contradiction`."""
        return self.gold_label == "contradiction"


def load_gold(path: str | Path) -> list[GoldPair]:
    """Load human-annotated contradiction gold pairs from a YAML file."""
    import yaml

    with Path(path).open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    raw_pairs = data.get("pairs", data) if isinstance(data, dict) else data
    pairs: list[GoldPair] = []
    for i, p in enumerate(raw_pairs or []):
        if p.get("gold_contradiction") is not None and p.get("gold_label") is None:
            label = "contradiction" if p["gold_contradiction"] else "neutral"
        else:
            label = p.get("gold_label", "neutral")
        pairs.append(
            GoldPair(
                id=str(p.get("id", i)),
                text_a=p["text_a"],
                text_b=p["text_b"],
                gold_label=label,
                similarity=p.get("similarity"),
                synthetic=bool(p.get("synthetic", False)),
            )
        )
    return pairs


# ---------- metrics ----------


def prf(tp: int, fp: int, fn: int) -> tuple[float | None, float | None, float | None]:
    """P/R/F1; N/A (None) when no cases. Confusion treats contradiction as positive."""
    if tp + fp == 0 and tp + fn == 0:
        return None, None, None
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f1


def _confusion(gold: list[bool], pred: list[bool]) -> tuple[int, int, int]:
    tp = sum(1 for g, p in zip(gold, pred, strict=False) if g and p)
    fp = sum(1 for g, p in zip(gold, pred, strict=False) if not g and p)
    fn = sum(1 for g, p in zip(gold, pred, strict=False) if g and not p)
    return tp, fp, fn


def bootstrap_ci(
    gold: list[bool], pred: list[bool], iters: int = BOOTSTRAP_ITERS, seed: int = SEED
) -> dict[str, tuple[float | None, float | None]]:
    """95% bootstrap CIs for P/R/F1 (contradiction-positive)."""
    rng = random.Random(seed)
    n = len(gold)
    samples: dict[str, list[float]] = {"precision": [], "recall": [], "f1": []}
    if n == 0:
        return dict.fromkeys(samples, (None, None))
    for _ in range(iters):
        idx = [rng.randrange(n) for _ in range(n)]
        g = [gold[i] for i in idx]
        p = [pred[i] for i in idx]
        tp, fp, fn = _confusion(g, p)
        prec, rec, f1 = prf(tp, fp, fn)
        if prec is not None:
            samples["precision"].append(prec)
        if rec is not None:
            samples["recall"].append(rec)
        if f1 is not None:
            samples["f1"].append(f1)

    def ci(vals: list[float]) -> tuple[float | None, float | None]:
        if not vals:
            return (None, None)
        s = sorted(vals)
        lo = s[int((CI_ALPHA / 2) * len(s))]
        hi = s[min(len(s) - 1, int((1 - CI_ALPHA / 2) * len(s)))]
        return (round(lo, 4), round(hi, 4))

    return {k: ci(v) for k, v in samples.items()}


def accuracy_per_label(gold_labels: list[str], pred_labels: list[str]) -> dict[str, float | None]:
    """Per-label accuracy (recall per class) + overall."""
    out: dict[str, float | None] = {}
    for lab in LABELS:
        idxs = [i for i, g in enumerate(gold_labels) if g == lab]
        if not idxs:
            out[lab] = None
        else:
            correct = sum(1 for i in idxs if pred_labels[i] == lab)
            out[lab] = round(correct / len(idxs), 4)
    total = len(gold_labels)
    out["overall"] = (
        round(sum(1 for g, p in zip(gold_labels, pred_labels, strict=False) if g == p) / total, 4)
        if total
        else None
    )
    return out


def pick_threshold(
    gold_dev: list[bool], scores_dev: list[float], grid: list[float] | None = None
) -> tuple[float, float]:
    """Choose `contradiction_threshold` maximizing F1 on DEV. Return (threshold, dev_f1)."""
    grid = grid or [round(0.05 * i, 2) for i in range(1, 20)]
    best_t, best_f1 = 0.5, -1.0
    for t in grid:
        pred = [s >= t for s in scores_dev]
        tp, fp, fn = _confusion(gold_dev, pred)
        _, _, f1 = prf(tp, fp, fn)
        f1v = f1 if f1 is not None else 0.0
        if f1v > best_f1:
            best_f1, best_t = f1v, t
    return best_t, round(best_f1, 4)


def _split(pairs: list[GoldPair], seed: int = SEED) -> tuple[list[GoldPair], list[GoldPair]]:
    rng = random.Random(seed)
    shuffled = list(pairs)
    rng.shuffle(shuffled)
    cut = int(len(shuffled) * DEV_FRACTION)
    return shuffled[:cut], shuffled[cut:]


# ---------- detection runner ----------


async def _score_pair(
    pair: GoldPair, mode: str, nli: object, threshold: float
) -> tuple[bool, float, str, bool]:
    """Return (pred_contradiction, score, pred_label, nli_ok)."""
    from palimpsesto.contradictions.detection import detect_pair  # type: ignore[import-not-found]

    res = await detect_pair(
        pair.text_a,
        pair.text_b,
        nli=nli,
        mode=mode,  # type: ignore[arg-type]
        similarity=pair.similarity,
        threshold=threshold,
    )
    nli_ok = not res.error and res.nli_status == "ok"
    # predicted label for accuracy-per-label (NLI label if available; else contradiction/neutral)
    pred_label = (
        res.nli_ab
        if res.nli_ab in LABELS
        else ("contradiction" if res.is_contradiction else "neutral")
    )
    return res.is_contradiction, res.score, pred_label, nli_ok


async def evaluate(
    gold_path: str, nli_mode: str = "fake", nli_model: str | None = None
) -> dict[str, Any]:
    """CLI entry point."""
    pairs = load_gold(gold_path)
    if len(pairs) < MIN_GOLD_PAIRS:
        return {
            "error": f"contradiction_gold has {len(pairs)} pairs; need >= {MIN_GOLD_PAIRS}. NOT inventing data.",
            "n_pairs": len(pairs),
            "blocked": True,
        }

    # build NLI
    nli: object
    if nli_mode == "real":
        from palimpsesto.config import settings  # type: ignore[import-not-found]
        from palimpsesto.llm.nli import build_nli_classifier  # type: ignore[import-not-found]

        nli = build_nli_classifier(
            backend=settings.nli_backend, model=nli_model or settings.nli_model
        )
    else:
        from palimpsesto.llm.nli import FakeNLI, NLIResult  # type: ignore[import-not-found]

        nli = FakeNLI(default=NLIResult(label="neutral", score=0.0))

    dev, test = _split(pairs)

    report: dict[str, Any] = {
        "seed": SEED,
        "n_pairs": len(pairs),
        "n_dev": len(dev),
        "n_test": len(test),
        "nli": "real" if nli_mode == "real" else "fake",
        "nli_model": nli_model,
        "min_gold_pairs": MIN_GOLD_PAIRS,
        "modes": {},
        "blocked": False,
    }

    nli_available_overall = True

    for mode in MODES:
        # ---- DEV: choose threshold on F1 (never tune on test) ----
        if mode == "rules_only":
            dev_scores: list[float] = []
            for p in dev:
                _, sc, _, _ = await _score_pair(p, mode, nli, 0.5)
                dev_scores.append(sc)
            best_t = 0.5  # rules-only threshold irrelevant (numeric); still pick on dev
            best_t, dev_f1 = pick_threshold([p.is_contradiction_gold for p in dev], dev_scores)
        else:
            dev_scores = []
            for p in dev:
                _, sc, _, ok = await _score_pair(p, mode, nli, 0.5)
                if not ok:
                    nli_available_overall = False
                dev_scores.append(sc)
            best_t, dev_f1 = pick_threshold([p.is_contradiction_gold for p in dev], dev_scores)

        # ---- TEST: evaluate with chosen threshold (no tuning on test) ----
        # NLI-unavailable pairs are UNVERIFIED: excluded from the metrics (never
        # counted as a "no contradiction" prediction), but reported.
        scored: list[tuple[bool, bool, str, str]] = []  # (gold, pred, pred_label, gold_label)
        nli_ok_test = True
        unscored = 0
        for p in test:
            is_c, _sc, lab, ok = await _score_pair(p, mode, nli, best_t)
            if not ok:
                nli_ok_test = False
                unscored += 1
                continue
            scored.append((p.is_contradiction_gold, is_c, lab, p.gold_label))

        gold_eval = [g for g, _, _, _ in scored]
        pred_eval = [c for _, c, _, _ in scored]
        pred_labels = [lab for _, _, lab, _ in scored]
        gold_labels = [gl for _, _, _, gl in scored]
        tp, fp, fn = _confusion(gold_eval, pred_eval)
        prec, rec, f1 = prf(tp, fp, fn)
        ci = bootstrap_ci(gold_eval, pred_eval)

        report["modes"][mode] = {
            "threshold_chosen_on_dev": best_t,
            "dev_f1": dev_f1,
            "test": {
                "precision": prec,
                "recall": rec,
                "f1": f1,
                "precision_ci95": ci["precision"],
                "recall_ci95": ci["recall"],
                "f1_ci95": ci["f1"],
                "tp": tp,
                "fp": fp,
                "fn": fn,
            },
            "nli_available": nli_ok_test,
            "n_test_scored": len(scored),
            "n_test_unscored": unscored,
            "unverified_rate": round(unscored / len(test), 4) if test else 0.0,
            "accuracy_per_label": accuracy_per_label(gold_labels, pred_labels),
        }

    report["nli_available_overall"] = nli_available_overall
    return report


def main() -> None:
    """CLI entry point."""
    import sys

    gold = GOLD_PATH_DEFAULT
    nli_mode = "fake"
    nli_model = None
    args = sys.argv[1:]
    pos = []
    i = 0
    while i < len(args):
        if args[i] == "--nli" and i + 1 < len(args):
            nli_mode = args[i + 1]
            i += 2
            continue
        if args[i] == "--nli-model" and i + 1 < len(args):
            nli_model = args[i + 1]
            i += 2
            continue
        pos.append(args[i])
        i += 1
    if pos:
        gold = pos[0]

    if not Path(gold).exists():
        print(
            json.dumps(
                {
                    "error": f"contradiction_gold.yaml not found at {gold}.",
                    "blocked": True,
                    "requirement": f"Provide >= {MIN_GOLD_PAIRS} manually annotated pairs. NOT inventing data.",
                    "template": "benchmark/data/contradiction_gold.template.yaml",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        raise SystemExit(1)

    result = asyncio.run(evaluate(gold, nli_mode, nli_model))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("blocked"):
        # Blocked (< MIN_GOLD_PAIRS) is a refusal, not a successful eval:
        # `make eval-contradictions` and the readiness gate rely on the
        # nonzero exit together with the printed reason.
        raise SystemExit(1)


if __name__ == "__main__":
    main()

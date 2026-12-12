"""Silver evaluation of the system (LS4) — SILVER, NOT B8.

Evaluates the NLI/contradiction component on `llm_silver` items with bootstrap
95% CIs, confusion matrix, abstain rate, per-`change_type` breakdown, coverage
and n. Threshold is tuned on DEV only; TEST is never read for tuning. Stored
with `threshold_source=silver_proxy` and `calibrated=proxy` (never `true`).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
from pathlib import Path
from typing import Any

import yaml

BANNER = "SILVER (LLM-annotated) — NOT B8"
LABELS = ("contradiction", "entailment", "neutral")
SEED = 42
DEV_FRACTION = 0.5
BOOTSTRAP_ITERS = 1000


def dataset_hash(path: Path) -> str:
    """SHA-256 of the silver dataset bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_silver(path: Path, *, policy: str = "strict") -> list[dict[str, Any]]:
    """Load silver items; strict uses `llm_silver`, majority re-aggregates votes.

    Args:
        path: Silver YAML path.
        policy: `strict` (headline) or `majority` (sensitivity only).
    """
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    items = data.get("items", [])
    if policy == "strict":
        return [i for i in items if i.get("label_source") == "llm_silver"]
    # majority sensitivity: re-aggregate recorded votes
    from scripts.eval.silver.aggregate import MAJORITY, Annotation, aggregate

    out: list[dict[str, Any]] = []
    for item in items:
        votes = [
            Annotation(
                annotator=v["annotator"], label=v["label"], confidence=v.get("confidence", "medium")
            )
            for v in item.get("votes", [])
        ]
        agg = aggregate(votes, policy=MAJORITY)
        if agg.tier == "llm_silver" and agg.label is not None:
            out.append({**item, "label": agg.label})
    return out


def prf(tp: int, fp: int, fn: int) -> tuple[float | None, float | None, float | None]:
    """Precision/recall/F1 (None when undefined)."""
    if tp + fp == 0 and tp + fn == 0:
        return None, None, None
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return round(p, 4), round(r, 4), round(f1, 4)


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
    if n == 0:
        return {"precision": (None, None), "recall": (None, None), "f1": (None, None)}
    samples: dict[str, list[float]] = {"precision": [], "recall": [], "f1": []}
    for _ in range(iters):
        idx = [rng.randrange(n) for _ in range(n)]
        tp, fp, fn = _confusion([gold[i] for i in idx], [pred[i] for i in idx])
        p, r, f = prf(tp, fp, fn)
        if p is not None:
            samples["precision"].append(p)
        if r is not None:
            samples["recall"].append(r)
        if f is not None:
            samples["f1"].append(f)

    def ci(vals: list[float]) -> tuple[float | None, float | None]:
        if not vals:
            return None, None
        s = sorted(vals)
        return round(s[int(0.025 * len(s))], 4), round(s[min(len(s) - 1, int(0.975 * len(s)))], 4)

    return {k: ci(v) for k, v in samples.items()}


def pick_threshold(gold_dev: list[bool], scores_dev: list[float]) -> tuple[float, float]:
    """Choose threshold maximizing F1 on DEV only."""
    grid = [round(0.05 * i, 2) for i in range(1, 20)]
    best_t, best_f1 = 0.5, -1.0
    for t in grid:
        tp, fp, fn = _confusion(gold_dev, [s >= t for s in scores_dev])
        _, _, f1 = prf(tp, fp, fn)
        f1v = f1 if f1 is not None else 0.0
        if f1v > best_f1:
            best_t, best_f1 = t, f1v
    return best_t, round(best_f1, 4)


def split(
    items: list[dict[str, Any]], seed: int = SEED
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministic DEV/TEST split."""
    shuffled = list(items)
    random.Random(seed).shuffle(shuffled)
    cut = int(len(shuffled) * DEV_FRACTION)
    return shuffled[:cut], shuffled[cut:]


async def _score(
    item: dict[str, Any], nli: Any, mode: str, threshold: float
) -> tuple[bool, float, str, bool]:
    from palimpsesto.contradictions.detection import detect_pair

    res = await detect_pair(
        item["premise"], item["hypothesis"], nli=nli, mode=mode, threshold=threshold
    )
    ok = not res.error and res.nli_status == "ok"
    label = (
        res.nli_ab
        if res.nli_ab in LABELS
        else ("contradiction" if res.is_contradiction else "neutral")
    )
    return res.is_contradiction, res.score, label, ok


async def evaluate(
    root: Path,
    silver_path: Path,
    *,
    nli_mode: str = "fake",
    mode: str = "nli_only",
    policy: str = "strict",
    persist: bool = False,
) -> dict[str, Any]:
    """Run the silver evaluation and return a provenance-tagged report."""
    items = load_silver(silver_path, policy=policy)
    report: dict[str, Any] = {
        "banner": BANNER,
        "provenance_class": "SILVER",
        "policy": policy,
        "nli": nli_mode,
        "mode": mode,
        "n_silver": len(items),
        "dataset_hash": dataset_hash(silver_path),
        "threshold_source": "silver_proxy",
        "calibrated": "proxy",
        "note": "Threshold tuned on DEV only. NOT B8; NOT gold; NOT human-verified.",
    }
    if not items:
        report["blocked"] = True
        report["reason"] = "no llm_silver items (strict policy); nothing to evaluate"
        return report

    from palimpsesto.llm.nli import FakeNLI, NLIResult

    nli: Any = FakeNLI(default=NLIResult(label="neutral", score=0.0))
    if nli_mode == "real":
        from palimpsesto.config import settings
        from palimpsesto.llm.nli import build_nli_classifier

        nli = build_nli_classifier(backend=settings.nli_backend, model=settings.nli_model)

    dev, test = split(items)
    gold_dev = [i["label"] == "contradiction" for i in dev]
    scores_dev: list[float] = []
    for item in dev:
        _, score, _, _ = await _score(item, nli, mode, 0.5)
        scores_dev.append(score)
    threshold, dev_f1 = pick_threshold(gold_dev, scores_dev)

    gold_test = [i["label"] == "contradiction" for i in test]
    pred_test: list[bool] = []
    abstain = 0
    per_change: dict[str, dict[str, int]] = {}
    for item in test:
        pred, _, _, ok = await _score(item, nli, mode, threshold)
        pred_test.append(pred)
        if not ok:
            abstain += 1
        ct = str(item.get("change_type", "unknown"))
        bucket = per_change.setdefault(ct, {"n": 0, "gold_contra": 0, "pred_contra": 0})
        bucket["n"] += 1
        bucket["gold_contra"] += int(item["label"] == "contradiction")
        bucket["pred_contra"] += int(pred)

    tp, fp, fn = _confusion(gold_test, pred_test)
    p, r, f1 = prf(tp, fp, fn)
    report.update(
        {
            "n_dev": len(dev),
            "n_test": len(test),
            "threshold": threshold,
            "dev_f1": dev_f1,
            "precision": p,
            "recall": r,
            "f1": f1,
            "bootstrap_95_ci": bootstrap_ci(gold_test, pred_test),
            "confusion": {
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": len(gold_test) - tp - fp - fn,
            },
            "abstain_rate": round(abstain / len(test), 4) if test else 0.0,
            "per_change_type": per_change,
            "git_sha": _git_sha(root),
        }
    )
    if persist:
        await _persist(report)
    return report


def _git_sha(root: Path) -> str:
    import subprocess

    try:
        res = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
        )  # noqa: S603
    except FileNotFoundError:
        return "unknown"  # git not installed (e.g. minimal runtime image)
    return res.stdout.strip() if res.returncode == 0 else "unknown"


async def _persist(report: dict[str, Any]) -> None:
    import os

    from palimpsesto.db.models import EvalRun
    from palimpsesto.db.session import db

    async def save() -> None:
        os.environ.setdefault("PALIMPSESTO_ENVIRONMENT", "development")
        async with db.session() as session:
            session.add(
                EvalRun(
                    config_json=json.dumps(
                        {
                            "dataset_hash": report["dataset_hash"],
                            "policy": report["policy"],
                            "split": "dev/test",
                            "annotator_manifest": "data/silver/annotator_manifest.json",
                            "provenance_class": "SILVER",
                        },
                        ensure_ascii=False,
                    ),
                    metrics_json=json.dumps(report, ensure_ascii=False),
                    git_sha=report.get("git_sha"),
                )
            )
            await session.commit()
        await db.close()

    await save()


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--silver", default="data/silver/contradictions.silver.yaml")
    parser.add_argument("--nli", default="fake", choices=["fake", "real"])
    parser.add_argument("--mode", default="nli_only", choices=["nli_only", "rules_only", "hybrid"])
    parser.add_argument("--policy", default="strict", choices=["strict", "majority"])
    parser.add_argument("--persist", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    report = asyncio.run(
        evaluate(
            root,
            root / args.silver,
            nli_mode=args.nli,
            mode=args.mode,
            policy=args.policy,
            persist=args.persist,
        )
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("blocked"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

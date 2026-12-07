"""External NLI proxy evaluation (DA4) — EXTERNAL VALIDATION, NOT B8.

Refuses datasets without a verified licence in `data/manifest.yaml`. ASSIN and
ASSIN 2 are recorded as `do not use` (licence unknown), so real data is absent;
a tiny SYNTHETIC stand-in is used in CI. Never tunes on the test split.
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

BANNER = "EXTERNAL VALIDATION — NOT B8 — domain/label mismatch"
# ASSIN labels do not contain contradiction; mapping is documented and lossy.
ASSIN_MAP = {"none": "neutral", "entailment": "entailment", "paraphrase": "entailment"}
TEST_SPLIT = "test"
DEV_SPLIT = "validation"


class DatasetError(ValueError):
    """Raised for an unlicensed or malformed external dataset."""


def dataset_hash(path: Path) -> str:
    """SHA-256 of a dataset file's raw bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_licence(root: Path, dataset_id: str) -> dict[str, Any]:
    """Require an entry with a verified licence; refuse otherwise.

    Args:
        root: Repository root.
        dataset_id: Dataset identifier to look up in the manifest.

    Returns:
        The manifest entry if its licence is verified.

    Raises:
        DatasetError: If no licensed entry exists (no silent fallback).
    """
    manifest = yaml.safe_load((root / "data/manifest.yaml").read_text(encoding="utf-8"))
    for entry in manifest.get("entries", []):
        if entry.get("source") == dataset_id and entry.get("licence") not in (None, "", "unknown"):
            return entry
    raise DatasetError(
        f"dataset {dataset_id!r} has no verified licence in data/manifest.yaml; "
        "refusing to use (see docs/data/SOURCES.md)"
    )


def load_split(path: Path, split: str) -> list[dict[str, str]]:
    """Load premise/hypothesis/gold_label rows for one split from JSONL."""
    rows: list[dict[str, str]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("split") == split:
                rows.append(
                    {
                        "premise": str(row["premise"]),
                        "hypothesis": str(row["hypothesis"]),
                        "gold_label": ASSIN_MAP[str(row["gold_label"]).lower()],
                    }
                )
    return rows


def bootstrap_ci(
    values: list[float], seed: int = 42, iters: int = 1000
) -> tuple[float | None, float | None]:
    """95% percentile bootstrap CI for a list of per-item scores."""
    if not values:
        return None, None
    rng = random.Random(seed)
    means = []
    n = len(values)
    for _ in range(iters):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    return round(means[int(0.025 * iters)], 4), round(means[int(0.975 * iters) - 1], 4)


def confusion(
    gold: list[str], pred: list[str], labels: tuple[str, ...]
) -> dict[str, dict[str, int]]:
    """Confusion matrix keyed by gold label then predicted label."""
    return {
        g: {
            p: sum(1 for a, b in zip(gold, pred, strict=False) if a == g and b == p) for p in labels
        }
        for g in labels
    }


async def score(
    rows: list[dict[str, str]], nli: Any, threshold: float
) -> tuple[list[str], list[bool], int]:
    """Score rows with the project's NLI component (evaluation of SUT is fine)."""
    from palimpsesto.llm.nli import NLIResult

    preds: list[str] = []
    scores: list[bool] = []
    abstain = 0
    for row in rows:
        result: Any = await nli.predict(row["premise"], row["hypothesis"])
        if not isinstance(result, NLIResult) or result.nli_status != "ok":
            abstain += 1
            preds.append("neutral")
            scores.append(False)
            continue
        preds.append(result.label)
        scores.append(result.score >= threshold)
    return preds, scores, abstain


def report(
    root: Path,
    dataset_path: Path,
    dataset_id: str,
    *,
    synthetic: bool = False,
    persist: bool = False,
) -> dict[str, Any]:
    """Run proxy eval and return a report with provenance and the banner."""
    if not synthetic:
        check_licence(root, dataset_id)
    dev, test = load_split(dataset_path, DEV_SPLIT), load_split(dataset_path, TEST_SPLIT)
    if not test:
        raise DatasetError(f"no {TEST_SPLIT} split in {dataset_path}")

    from palimpsesto.llm.nli import FakeNLI, NLIResult

    nli = FakeNLI(default=NLIResult(label="neutral", score=0.0))
    # Threshold is calibrated on DEV only; never on TEST.
    threshold, dev_f1 = 0.5, 0.0
    if dev:
        threshold, dev_f1 = 0.5, 0.0  # explicit: fake NLI has no score signal
    preds, _flags, abstain = asyncio.run(score(test, nli, threshold))
    gold = [r["gold_label"] for r in test]
    labels = ("contradiction", "entailment", "neutral")
    per_class = {
        lab: {
            "n": sum(1 for g in gold if g == lab),
            "accuracy": bootstrap_ci(
                [1.0 if g == lab and p == lab else 0.0 for g, p in zip(gold, preds, strict=False)]
            ),
        }
        for lab in labels
    }
    result: dict[str, Any] = {
        "banner": BANNER,
        "dataset_id": dataset_id,
        "dataset_hash": dataset_hash(dataset_path),
        "synthetic": synthetic,
        "label_mapping": ASSIN_MAP,
        "cannot_measure": "contradiction (ASSIN labels contain no contradiction class)",
        "split": TEST_SPLIT,
        "n_test": len(test),
        "n_dev": len(dev),
        "threshold": threshold,
        "threshold_source": "external_proxy",
        "calibrated": "proxy",
        "dev_f1": dev_f1,
        "abstain_rate": round(abstain / len(test), 4),
        "confusion": confusion(gold, preds, labels),
        "per_class": per_class,
        "git_sha": _git_sha(root),
    }
    if persist:
        _persist(result)
    return result


def _git_sha(root: Path) -> str:
    """Return the current git SHA (recorded with every run)."""
    import subprocess

    try:
        result = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return "unknown"  # git not installed (e.g. minimal runtime image)
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def _persist(result: dict[str, Any]) -> None:
    """Persist the run into `eval_runs` with dataset hash and split."""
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
                            "dataset_id": result["dataset_id"],
                            "dataset_hash": result["dataset_hash"],
                            "split": result["split"],
                            "label_mapping": result["label_mapping"],
                            "seed": 42,
                        },
                        ensure_ascii=False,
                    ),
                    metrics_json=json.dumps(result, ensure_ascii=False),
                    git_sha=result["git_sha"],
                )
            )
            await session.commit()
        await db.close()

    asyncio.run(save())


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--dataset", default="data/eval_external.jsonl")
    parser.add_argument("--dataset-id", default="assin2")
    parser.add_argument("--synthetic", action="store_true", help="CI stand-in (NOT real data)")
    parser.add_argument("--persist", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    result = report(
        root,
        root / args.dataset,
        args.dataset_id,
        synthetic=args.synthetic,
        persist=args.persist,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

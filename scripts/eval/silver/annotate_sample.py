"""Stratified blind sample of silver items for the minimal human step (LS6).

Draws a stratified random sample (default n=40) from the silver set, **hides
the silver label**, includes some `needs_human` items, and emits a draft in the
format consumed by `make annotate-contradictions`. Nothing here is executed as
human review; the sample is only prepared.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

SEED = 42


def sample(silver_path: Path, out_path: Path, *, n: int = 40, seed: int = SEED) -> dict[str, Any]:
    """Draw a stratified blind sample; return counts (no labels revealed)."""
    data = yaml.safe_load(silver_path.read_text(encoding="utf-8"))
    items = data.get("items", [])
    rng = random.Random(seed)
    strata: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        key = f"{item.get('label_source')}:{item.get('change_type', 'unknown')}"
        strata[key].append(item)
    keys = sorted(strata)
    rng.shuffle(keys)
    picked: list[dict[str, Any]] = []
    idx = 0
    while len(picked) < n and keys:
        key = keys[idx % len(keys)]
        group = strata[key]
        if group:
            picked.append(group.pop(rng.randrange(len(group))))
        else:
            keys.remove(key)
            idx -= 1
        idx += 1
        if not any(strata.values()):
            break
    rng.shuffle(picked)
    out_items = [
        {
            "id": str(item["id"]),
            "premise": item["premise"],
            "hypothesis": item["hypothesis"],
            "doc_id": item.get("doc_id", ""),
            "evidence": item.get("evidence", {}),
            "proposed_label": None,  # BLIND: silver label hidden
            "label_source": "auto_proposed",
            "verified": False,
            "annotator": None,
        }
        for item in picked
    ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "note": "BLIND sample from silver for human review; silver label hidden; NOT gold.",
                "seed": seed,
                "items": out_items,
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return {
        "n": len(out_items),
        "seed": seed,
        "out": str(out_path),
        "note": "silver label hidden; includes needs_human when present",
    }


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--n", type=int, default=40)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--silver", default="data/silver/contradictions.silver.yaml")
    parser.add_argument("--out", default="data/silver/annotate_sample.draft.yaml")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    print(
        json.dumps(
            sample(root / args.silver, root / args.out, n=args.n, seed=args.seed),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

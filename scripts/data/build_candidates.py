"""Build DA2 contradiction candidates from the real corpus (independent miner)."""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path

import yaml

from scripts.data.miner import Candidate, cross_section_pair, mine_pair, stratify, write_draft

TARGET = 140
SEED = 42


def build(root: Path, target: int = TARGET, seed: int = SEED) -> dict[str, object]:
    """Mine, stratify and write the candidate draft from real stored versions."""
    manifest = yaml.safe_load((root / "data/manifest.yaml").read_text(encoding="utf-8"))
    by_doc: dict[str, list[dict[str, object]]] = {}
    for entry in manifest["entries"]:
        by_doc.setdefault(str(entry["doc_id"]), []).append(entry)

    pool: list[Candidate] = []
    for doc_id, entries in by_doc.items():
        ordered = sorted(entries, key=lambda e: (str(e["valid_from"]), str(e["revision_id"])))
        also_non_adjacent = [
            (ordered[i], ordered[j])
            for i in range(len(ordered))
            for j in range(i + 2, len(ordered))
        ]
        for old, new in list(zip(ordered, ordered[1:], strict=False)) + also_non_adjacent:
            old_text = (root / str(old["local_path"])).read_text(encoding="utf-8")
            new_text = (root / str(new["local_path"])).read_text(encoding="utf-8")
            pool.extend(
                mine_pair(
                    old_text,
                    new_text,
                    doc_id=doc_id,
                    old_rev=str(old["revision_id"]),
                    new_rev=str(new["revision_id"]),
                    evidence_extra={
                        "edit_summary": str(new.get("edit_summary", "")),
                        "permalink": str(new["url"]),
                        "licence": str(new["licence"]),
                        "attribution": str(new["attribution"]),
                    },
                )
            )

    # Negative controls: unrelated pairs from different documents/sections.
    rng = random.Random(seed)
    flat = [
        (e, str((root / str(e["local_path"])).read_text(encoding="utf-8")))
        for e in manifest["entries"]
    ]
    rng.shuffle(flat)
    for i in range(0, len(flat) - 1, 2):
        entry_a, text_a = flat[i]
        entry_b, text_b = flat[i + 1]
        from scripts.data.miner import sentences

        sa, sb = sentences(text_a), sentences(text_b)
        if sa and sb:
            pool.append(
                cross_section_pair(
                    sa[0],
                    sb[-1],
                    doc_id=str(entry_a["doc_id"]),
                    rev_a=str(entry_a["revision_id"]),
                    rev_b=str(entry_b["revision_id"]),
                    url=str(entry_b["url"]),
                )
            )

    sample = stratify(pool, target, seed)
    strata = dict(Counter(c.change_type for c in sample))
    out = root / "data/candidates/contradictions.draft.yaml"
    write_draft(sample, out, seed=seed, strata=strata)
    return {
        "pool": len(pool),
        "sampled": len(sample),
        "strata": strata,
        "draft": str(out.relative_to(root)),
    }


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--target", type=int, default=TARGET)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    print(
        json.dumps(
            build(Path(args.root).resolve(), args.target, args.seed), ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()

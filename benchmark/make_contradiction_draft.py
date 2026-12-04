"""Generate contradiction candidates as a DRAFT for human annotation (B8).

Produces `benchmark/data/contradiction_gold.draft.yaml` (NOT contradiction_gold.yaml):
- `find_candidates` on the real DB (`as_of`, cross-doc, top-k + max_pairs); optional
  ingest `examples/` or a docs dir.
- `gold_label: null`, `gold_contradiction: null`, `synthetic: false`.
- NO labels assigned, NO evaluation, NO invented data. You annotate + verify,
  then `cp contradiction_gold.draft.yaml contradiction_gold.yaml`, rename `draft`->real,
  ensure >= 40 annotated pairs, `make eval-contradictions`.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import date
from pathlib import Path

OUT_DEFAULT = "benchmark/data/contradiction_gold.draft.yaml"
EXAMPLES_DIR = Path(__file__).parent.parent / "examples"


def _draft_entry(idx: int, text_a: str, text_b: str, similarity, doc_a, doc_b, as_of) -> dict:
    return {
        "id": f"draft-{idx:03d}",
        "text_a": text_a,
        "text_b": text_b,
        "doc_a": doc_a,
        "doc_b": doc_b,
        "similarity": round(similarity, 4) if similarity is not None else None,
        "as_of": as_of.isoformat() if as_of else None,
        "gold_label": None,  # contradiction | entailment | neutral  -> FILL BY HUMAN
        "gold_contradiction": None,  # true/false -> FILL BY HUMAN
        "synthetic": False,  # NOT synthetic eval data; NOT invented
    }


async def generate_draft(
    out_path: str, docs_dir: str | None, as_of: date, min_similarity: float, max_pairs: int
) -> int:
    """CLI entry point."""
    from palimpsesto.db.session import db

    entries: list[dict] = []

    async with db.session() as session:
        # optionally ingest a docs dir (synthetic examples or user's own docs)
        if docs_dir:
            from palimpsesto.ingest.pipeline import IngestionPipeline

            pipe = IngestionPipeline(session)
            src = Path(docs_dir)
            if src.exists():
                for f in src.glob("*"):
                    if f.is_file() and f.suffix.lower() in {".md", ".txt", ".pdf", ".docx"}:
                        await pipe.ingest_document(f, f.stem, date.today())

        from palimpsesto.contradictions.candidates import find_candidates

        cand = await find_candidates(
            session, as_of=as_of, min_similarity=min_similarity, max_pairs=max_pairs
        )
        for pair in cand.pairs:
            entries.append(
                _draft_entry(
                    len(entries) + 1,
                    pair.chunk_a.text,
                    pair.chunk_b.text,
                    pair.similarity,
                    pair.chunk_a.document_title,
                    pair.chunk_b.document_title,
                    as_of,
                )
            )

    await db.close()

    import yaml

    header = (
        "# DRAFT for human annotation (B8). NOT contradiction_gold.yaml. NOT invented.\n"
        "# Fill gold_label (contradiction|entailment|neutral) + gold_contradiction (true/false) for each.\n"
        "# synthetic stays false unless YOU mark a pair synthetic. Rename + cp to contradiction_gold.yaml when >=40 annotated.\n"
    )
    payload = {
        "version": 1,
        "synthetic": False,
        "note": "DRAFT; not evaluation data; annotate by hand",
        "pairs": entries,
    }
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with Path(out_path).open("w", encoding="utf-8") as fh:
        fh.write(header + yaml.safe_dump(payload, allow_unicode=True, sort_keys=False))
    return len(entries)


def main() -> None:
    """CLI entry point."""
    args = sys.argv[1:]
    out = OUT_DEFAULT
    docs_dir = None
    as_of = date.today()
    min_similarity = 0.4
    max_pairs = 500
    i = 0
    pos = []
    while i < len(args):
        if args[i] == "--docs-dir" and i + 1 < len(args):
            docs_dir = args[i + 1]
            i += 2
            continue
        if args[i] == "--as-of" and i + 1 < len(args):
            as_of = date.fromisoformat(args[i + 1])
            i += 2
            continue
        if args[i] == "--min-similarity" and i + 1 < len(args):
            min_similarity = float(args[i + 1])
            i += 2
            continue
        if args[i] == "--max-pairs" and i + 1 < len(args):
            max_pairs = int(args[i + 1])
            i += 2
            continue
        pos.append(args[i])
        i += 1
    if pos:
        out = pos[0]

    n = asyncio.run(generate_draft(out, docs_dir, as_of, min_similarity, max_pairs))
    print(
        json.dumps(
            {
                "draft": out,
                "n_candidates": n,
                "annotated": False,
                "note": "Fill gold_label; NOT invented; NOT B8 gold.",
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()

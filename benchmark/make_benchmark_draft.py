"""Scaffold a DRAFT benchmark question set for human annotation (Fase 4 §12).

Produces `benchmark/data/questions.draft.yaml` (NOT questions.yaml):
- `gold_answer: null`, `gold_evidence: []`, `gold_label: null`, `synthetic`.
- NO labels invented, NO evaluation. You annotate + verify; rename to `questions.yaml`;
  need 10-20 docs + 100-200 Q PT-PT (§12); 2nd annotator + concordance.
- types §12: point_in_time, change, contradiction, no_evidence, multi_doc.
"""

from __future__ import annotations

import sys
from pathlib import Path

OUT_DEFAULT = "benchmark/data/questions.draft.yaml"

# NOT invented gold; just question SKELETONS to annotate. `synthetic` flag set by you.
_SKELETON_TYPES = ["point_in_time", "change", "contradiction", "no_evidence", "multi_doc"]


def main() -> None:
    """CLI entry point."""
    out = sys.argv[1] if len(sys.argv) > 1 else OUT_DEFAULT
    docs_dir = sys.argv[2] if len(sys.argv) > 2 else "examples"

    docs = []
    src = Path(docs_dir)
    if src.exists():
        docs = sorted(
            p.name
            for p in src.glob("*")
            if p.is_file() and p.suffix.lower() in {".md", ".txt", ".pdf", ".docx"}
        )

    skeletons = []
    for i, qtype in enumerate(_SKELETON_TYPES):
        skeletons.append(
            {
                "id": f"q-draft-{i + 1:03d}",
                "doc_id": docs[0] if docs else "",
                "type": qtype,
                "text": "",  # FILL question in PT-PT
                "as_of": None,
                "gold_answer": None,  # FILL
                "gold_evidence": [],  # FILL [{version, section, document}]
                "gold_label": None,  # contradiction/entailment/neutral if applicable
                "synthetic": None,  # true/false -> you decide
            }
        )

    import yaml

    header = (
        "# DRAFT benchmark questions (Fase 4 §12). NOT questions.yaml. NOT invented.\n"
        "# Fill text/as_of/gold_answer/gold_evidence + 2nd annotator + concordance.\n"
        "# Need 10-20 docs + 100-200 Q PT-PT. types: point_in_time,change,contradiction,no_evidence,multi_doc.\n"
    )
    payload = {"version": 1, "docs_seen": docs, "n_docs": len(docs), "questions": skeletons}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with Path(out).open("w", encoding="utf-8") as fh:
        fh.write(header + yaml.safe_dump(payload, allow_unicode=True, sort_keys=False))
    print(f"draft={out} n_docs={len(docs)} skeletons={len(skeletons)} NOT invented")


if __name__ == "__main__":
    main()

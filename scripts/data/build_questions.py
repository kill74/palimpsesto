"""Constructed temporal QA from real stored versions (DA3).

Gold answers are read **mechanically** from real versions; no human-authored
question or human label is invented. Output `data/benchmark/questions.draft.yaml`
with `label_source: constructed`. Per benchmark §12 (`annotation_guidelines.md`)
questions require human authoring/spot-check before `questions.yaml`, so this
pipeline **stops at the draft** and never writes a gold file.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

import yaml

from scripts.data.miner import sentences

TARGET = 150
SEED = 42
_NUM = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")

_TEMPLATES = {
    "value_at": "Segundo a versão em vigor em {as_of}, qual é o valor apresentado no trecho: «{span}»?",
    "changed_between": "O que mudou entre a versão {v1} e a versão {v2} no trecho: «{span}»?",
    "first_version_with": "Em que versão apareceu pela primeira vez o trecho «{span}»?",
    "no_evidence": "Em {as_of}, havia evidência para o trecho «{span}» neste documento?",
}


def cleaned_text(text: str) -> str:
    """Return the normalized text that answer spans index into."""
    return re.sub(r"\s+", " ", re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL))


def _span(text: str, needle: str) -> dict[str, object]:
    """Locate `needle` in `text` and return a verifiable character span."""
    # `sentences()` strips HTML comments and collapses whitespace. Reconstruct
    # the same cleaned text so offsets always resolve against a stored version.
    cleaned = cleaned_text(text)
    pattern = re.compile(r"\s+".join(re.escape(w) for w in needle.split()))
    match = pattern.search(cleaned)
    if match is None:
        raise ValueError("span not found")
    return {
        "version_id": "",
        "start": match.start(),
        "end": match.end(),
        "text": cleaned[match.start() : match.end()],
    }


def build(root: Path, target: int = TARGET, seed: int = SEED) -> dict[str, object]:
    """Build constructed QA items from real normalized versions."""
    manifest = yaml.safe_load((root / "data/manifest.yaml").read_text(encoding="utf-8"))
    rng = random.Random(seed)
    docs: dict[str, list[dict[str, object]]] = {}
    for e in manifest["entries"]:
        docs.setdefault(str(e["doc_id"]), []).append(e)
    for entries in docs.values():
        entries.sort(key=lambda e: (str(e["valid_from"]), str(e["revision_id"])))

    items: list[dict[str, object]] = []
    for doc_id, entries in docs.items():
        if len(entries) < 2:
            continue
        for old, new in zip(entries, entries[1:], strict=False):
            old_text = (root / str(old["local_path"])).read_text(encoding="utf-8")
            new_text = (root / str(new["local_path"])).read_text(encoding="utf-8")
            for text, entry, template in (
                (new_text, new, "value_at"),
                (old_text, old, "value_at"),
                (new_text, new, "changed_between"),
            ):
                candidates = [s for s in sentences(text) if _NUM.search(s)]
                if not candidates:
                    continue
                span_text = rng.choice(candidates)
                span = _span(text, span_text)
                span["version_id"] = entry["revision_id"]
                numbers = _NUM.findall(span_text)
                q = _TEMPLATES[template].format(
                    as_of=entry["valid_from"],
                    v1=old["revision_id"],
                    v2=new["revision_id"],
                    span=span_text,
                )
                items.append(
                    {
                        "id": f"q-{len(items) + 1:04d}",
                        "doc_id": doc_id,
                        "type": "point_in_time" if template == "value_at" else "change",
                        "template_id": template,
                        "text": q,
                        "question_template": template,
                        "as_of": entry["valid_from"],
                        "known_at": None,
                        "gold_answer": numbers[0] if numbers else span_text[:40],
                        "answer_span": span,
                        "gold_evidence": [{"version": entry["revision_id"], "document": doc_id}],
                        "label_source": "constructed",
                        "answerable": True,
                        "paraphrased": False,
                        "synthetic": False,
                    }
                )

        # first_version_with: a term present in the last version, absent in first.
        first_text = (root / str(entries[0]["local_path"])).read_text(encoding="utf-8")
        last_text = (root / str(entries[-1]["local_path"])).read_text(encoding="utf-8")
        for term in sentences(last_text)[:3]:
            if term not in first_text:
                span = _span(last_text, term)
                span["version_id"] = entries[-1]["revision_id"]
                items.append(
                    {
                        "id": f"q-{len(items) + 1:04d}",
                        "doc_id": doc_id,
                        "type": "point_in_time",
                        "template_id": "first_version_with",
                        "text": _TEMPLATES["first_version_with"].format(span=term),
                        "as_of": entries[-1]["valid_from"],
                        "known_at": None,
                        "gold_answer": str(entries[-1]["revision_id"]),
                        "answer_span": span,
                        "gold_evidence": [
                            {"version": entries[-1]["revision_id"], "document": doc_id}
                        ],
                        "label_source": "constructed",
                        "answerable": True,
                        "paraphrased": False,
                        "synthetic": False,
                    }
                )
                break

        # no_evidence: a fact from the last version absent at an earlier as_of.
        early = entries[0]
        early_text = (root / str(early["local_path"])).read_text(encoding="utf-8")
        late_span = sentences(last_text)
        if late_span:

            def present(raw: str, needle: str) -> bool:
                return re.search(r"\s+".join(re.escape(w) for w in needle.split()), raw) is not None

            absent = next((s for s in late_span if not present(early_text, s)), None)
            if absent:
                items.append(
                    {
                        "id": f"q-{len(items) + 1:04d}",
                        "doc_id": doc_id,
                        "type": "no_evidence",
                        "template_id": "no_evidence",
                        "text": _TEMPLATES["no_evidence"].format(
                            as_of=early["valid_from"], span=absent
                        ),
                        "as_of": early["valid_from"],
                        "known_at": None,
                        "gold_answer": "sem evidência",
                        "answer_span": {
                            "version_id": "",
                            "start": None,
                            "end": None,
                            "text": absent,
                        },
                        "gold_evidence": [],
                        "label_source": "constructed",
                        "answerable": False,
                        "paraphrased": False,
                        "synthetic": False,
                    }
                )

    rng.shuffle(items)
    chosen = items[:target]
    # Verify every answerable span reproduces the gold answer from stored text.
    for item in chosen:
        if item["answerable"]:
            version = root / str(
                next(
                    e["local_path"]
                    for e in manifest["entries"]
                    if str(e["revision_id"]) == str(item["answer_span"]["version_id"])
                    and str(e["doc_id"]) == str(item["doc_id"])
                )
            )
            text = cleaned_text(version.read_text(encoding="utf-8"))
            span = item["answer_span"]
            assert text[int(span["start"]) : int(span["end"])] == span["text"]
            assert (
                item["gold_answer"] in str(span["text"])
                or item["template_id"] == "first_version_with"
            )
        elif item["gold_evidence"]:
            raise RuntimeError(f"unanswerable item {item['id']} has gold evidence")

    out = root / "data/benchmark/questions.draft.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "seed": seed,
        "note": "CONSTRUCTED draft (gold read mechanically from real versions). NOT questions.yaml. NOT B8. Human spot-check required (§12).",
        "strata": dict(Counter(str(i["template_id"]) for i in chosen)),
        "n_docs": len({str(i["doc_id"]) for i in chosen}),
        "questions": chosen,
    }
    out.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return {
        "generated": len(items),
        "written": len(chosen),
        "strata": payload["strata"],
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

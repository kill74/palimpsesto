"""Constructed temporal QA from real stored versions (DA3).

Gold answers are read **mechanically** from real versions; no human-authored
question or human label is invented. Output `data/benchmark/questions.draft.yaml`
with `label_source: constructed`. Per benchmark §12 (`annotation_guidelines.md`)
questions require human authoring/spot-check before `questions.yaml`, so this
pipeline **stops at the draft** and never writes a gold file.

Mechanical quality gates (deterministic, no LLM):
* the answer is masked in the quoted span (no answer leakage);
* the quoted (masked) span occurs exactly once in the source version;
* the span contains exactly one numeric candidate;
* the span reproduces from the stored text and contains the gold answer;
* a small PT-PT heuristic rejects Brazilian-Portuguese markers.

Items that fail a mechanical check are **dropped** and counted by reason; the
LLM review (`scripts/eval/silver/review_questions.py`) stays a separate,
opinion-only pass. Neither pass may edit the gold answer or span.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Any, cast

import yaml

from scripts.data.miner import sentences

TARGET = 150
SEED = 42
_NUM = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")
_ANSWER_MASK = "____"
# Documented heuristic, not a linguistic authority: common BR-PT markers.
_BR_MARKERS = ("você", "vocês", "a gente", "celular", "ônibus", "planejamento", "time ")
# Wiki markup / URLs make a quoted span unnatural for a question.
_MARKUP = re.compile(r"[{}\[\]<>|]|https?://|==")
_MAX_SPAN = 240

_TEMPLATES = {
    "value_at": (
        "No documento {doc}, segundo a versão em vigor em {as_of}, qual é o número "
        "que falta no trecho: «{span}»?"
    ),
    "changed_between": (
        "No documento {doc}, entre a versão {v1} e a versão {v2}, qual é o novo número "
        "no trecho: «{span}»?"
    ),
    "first_version_with": (
        "No documento {doc}, em que versão apareceu pela primeira vez o trecho «{span}»?"
    ),
    "no_evidence": "No documento {doc}, em {as_of}, havia evidência para o trecho «{span}»?",
}


def cleaned_text(text: str) -> str:
    """Return the normalized text that answer spans index into."""
    return re.sub(r"\s+", " ", re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL))


def _span(text: str, needle: str) -> dict[str, object]:
    """Locate `needle` in `text` and return a verifiable character span.

    Raises:
        ValueError: If `needle` is not found in the cleaned text.
    """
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


def _norm(text: str) -> str:
    """Case/space/punctuation-insensitive form for leakage checks."""
    return re.sub(r"\s+", " ", re.sub(r"[«»\"'`.,;:!?()\[\]{}]", "", text.casefold())).strip()


def answer_leaks(question: str, answer: str) -> bool:
    """True when the gold answer appears (normalized) in the question text."""
    normalized = _norm(str(answer))
    return bool(normalized) and normalized in _norm(question)


def count_occurrences(text: str, needle: str) -> int:
    """Number of occurrences of `needle` in `text`, whitespace-insensitive."""
    pattern = r"\s+".join(re.escape(word) for word in needle.split())
    return len(re.findall(pattern, text)) if pattern else 0


def count_masked_occurrences(text: str, masked: str) -> int:
    """Occurrences of a blanked context (the blank matches one number)."""
    pattern = r"\s+".join(re.escape(word) for word in masked.split())
    pattern = pattern.replace(re.escape(_ANSWER_MASK), r"\d+(?:[.,]\d+)?%?")
    return len(re.findall(pattern, text))


def mask_number(span_text: str, number: str) -> str:
    """Replace the single numeric answer with a blank marker."""
    return re.sub(rf"(?<!\d){re.escape(number)}(?!\d)", _ANSWER_MASK, span_text, count=1)


def br_isms(text: str) -> list[str]:
    """Return the BR-PT marker heuristics found in `text`."""
    lowered = text.casefold()
    return [marker for marker in _BR_MARKERS if marker in lowered]


def check_item(item: dict[str, object], text: str) -> list[str]:
    """Deterministic issues for one item (empty list = mechanically clean).

    Args:
        item: Constructed question item.
        text: Cleaned source-version text where the span lives.

    Returns:
        Issue codes, e.g. ``answer_leakage`` or ``span_not_unique``.
    """
    issues: list[str] = []
    question = str(item["text"])
    if br_isms(question):
        issues.append("br_ism")
    if answer_leaks(question, str(item["gold_answer"])):
        issues.append("answer_leakage")
    span = item["answer_span"]
    assert isinstance(span, dict)  # internal shape, set by build()
    if item.get("answerable"):
        start, end = int(span["start"]), int(span["end"])
        span_text = str(span["text"])
        if text[start:end] != span_text:
            issues.append("span_not_reproducible")
        if count_occurrences(text, span_text) != 1:
            issues.append("span_not_unique")
        if item["template_id"] != "first_version_with":
            if str(item["gold_answer"]) not in span_text:
                issues.append("answer_outside_span")
            quoted = re.search(r"«(.*)»", question)
            if quoted:
                if count_masked_occurrences(text, quoted.group(1)) != 1:
                    issues.append("quoted_context_not_unique")
                if quoted.group(1).count(_ANSWER_MASK) != 1:
                    issues.append("ambiguous_blank_count")
    if item["template_id"] in ("value_at", "changed_between") and str(item["as_of"]) not in question:
        issues.append("missing_as_of")
    return issues


def _version_text(root: Path, entry: dict[str, object]) -> str:
    return cleaned_text((root / str(entry["local_path"])).read_text(encoding="utf-8"))


def _make_item(
    *,
    doc_id: str,
    template: str,
    question: str,
    as_of: str,
    gold: str,
    span: dict[str, object],
    answerable: bool,
    evidence: list[dict[str, str]],
) -> dict[str, object]:
    """Assemble one draft item without writing a gold file."""
    return {
        "id": "",
        "doc_id": doc_id,
        "type": "no_evidence"
        if template == "no_evidence"
        else ("change" if template == "changed_between" else "point_in_time"),
        "template_id": template,
        "text": question,
        "question_template": template,
        "as_of": as_of,
        "known_at": None,
        "gold_answer": gold,
        "answer_span": span,
        "gold_evidence": evidence,
        "label_source": "constructed",
        "answerable": answerable,
        "paraphrased": False,
        "synthetic": False,
    }


def _value_candidates(
    version_text: str, rng: random.Random, limit: int = 2
) -> list[tuple[str, str, str]]:
    """(masked sentence, unique number, original sentence) triples."""
    found: list[tuple[str, str, str]] = []
    candidates = [
        s
        for s in sentences(version_text)
        if len(_NUM.findall(s)) == 1 and len(s) <= _MAX_SPAN and not _MARKUP.search(s)
    ]
    rng.shuffle(candidates)
    for sentence in candidates:
        number = _NUM.findall(sentence)[0]
        masked = mask_number(sentence, number)
        if (
            masked != sentence
            and count_masked_occurrences(version_text, masked) == 1
            and count_occurrences(version_text, sentence) == 1
        ):
            found.append((masked, number, sentence))
        if len(found) >= limit:
            break
    return found


def build(root: Path, target: int = TARGET, seed: int = SEED) -> dict[str, object]:
    """Build constructed QA items from real normalized versions.

    Args:
        root: Repository root with `data/manifest.yaml` and normalized files.
        target: Maximum number of questions to write.
        seed: Deterministic seed for candidate selection.

    Returns:
        Summary with generated/written counts, strata and dropped reasons.
    """
    manifest = yaml.safe_load((root / "data/manifest.yaml").read_text(encoding="utf-8"))
    rng = random.Random(seed)
    docs: dict[str, list[dict[str, object]]] = {}
    for e in manifest["entries"]:
        docs.setdefault(str(e["doc_id"]), []).append(e)
    for entries in docs.values():
        entries.sort(key=lambda e: (str(e["valid_from"]), str(e["revision_id"])))

    items: list[dict[str, object]] = []
    seen: set[tuple[str, str, str]] = set()
    for doc_id, entries in docs.items():
        if len(entries) < 2:
            continue
        for old, new in zip(entries, entries[1:], strict=False):
            old_text = _version_text(root, old)
            new_text = _version_text(root, new)
            for text, entry in ((new_text, new), (old_text, old)):
                for masked, number, original in _value_candidates(text, rng):
                    question = _TEMPLATES["value_at"].format(
                        doc=doc_id, as_of=entry["valid_from"], span=masked
                    )
                    span = _span(text, original)
                    span["version_id"] = entry["revision_id"]
                    key = ("value_at", str(entry["revision_id"]), str(span["start"]))
                    if key in seen:
                        continue
                    seen.add(key)
                    items.append(
                        _make_item(
                            doc_id=doc_id,
                            template="value_at",
                            question=question,
                            as_of=str(entry["valid_from"]),
                            gold=number,
                            span=span,
                            answerable=True,
                            evidence=[{"version": str(entry["revision_id"]), "document": doc_id}],
                        )
                    )
            # changed_between: same masked context, different number in old/new.
            old_masked = {
                mask_number(s, _NUM.findall(s)[0]): _NUM.findall(s)[0]
                for s in sentences(old_text)
                if len(_NUM.findall(s)) == 1
            }
            for masked, number, original in _value_candidates(new_text, rng, limit=2):
                if masked in old_masked and old_masked[masked] != number:
                    question = _TEMPLATES["changed_between"].format(
                        doc=doc_id,
                        v1=old["revision_id"],
                        v2=new["revision_id"],
                        span=masked,
                    )
                    span = _span(new_text, original)
                    span["version_id"] = new["revision_id"]
                    key = ("changed_between", str(new["revision_id"]), str(span["start"]))
                    if key in seen:
                        continue
                    seen.add(key)
                    items.append(
                        _make_item(
                            doc_id=doc_id,
                            template="changed_between",
                            question=question,
                            as_of=str(new["valid_from"]),
                            gold=number,
                            span=span,
                            answerable=True,
                            evidence=[{"version": str(new["revision_id"]), "document": doc_id}],
                        )
                    )

        # first_version_with: the FIRST version that contains the term (not the last).
        first_text = _version_text(root, entries[0])
        last_text = _version_text(root, entries[-1])
        for term in sentences(last_text)[:5]:
            first_entry = next(
                (e for e in entries if term in _version_text(root, e)),
                None,
            )
            if first_entry is None or first_entry is entries[0]:
                continue
            if term in first_text:
                continue
            span = _span(_version_text(root, first_entry), term)
            span["version_id"] = first_entry["revision_id"]
            question = _TEMPLATES["first_version_with"].format(doc=doc_id, span=term)
            key = ("first_version_with", str(first_entry["revision_id"]), str(span["start"]))
            if key in seen:
                continue
            seen.add(key)
            items.append(
                _make_item(
                    doc_id=doc_id,
                    template="first_version_with",
                    question=question,
                    as_of=str(first_entry["valid_from"]),
                    gold=str(first_entry["revision_id"]),
                    span=span,
                    answerable=True,
                    evidence=[{"version": str(first_entry["revision_id"]), "document": doc_id}],
                )
            )
            break

        # no_evidence: a fact from the last version absent at the first as_of.
        if last_text:
            absent = next(
                (
                    s
                    for s in sentences(last_text)
                    if len(s) <= _MAX_SPAN
                    and not _MARKUP.search(s)
                    and count_occurrences(first_text, s) == 0
                ),
                None,
            )
            if absent:
                items.append(
                    _make_item(
                        doc_id=doc_id,
                        template="no_evidence",
                        question=_TEMPLATES["no_evidence"].format(
                            doc=doc_id, as_of=entries[0]["valid_from"], span=absent
                        ),
                        as_of=str(entries[0]["valid_from"]),
                        gold="sem evidência",
                        span={
                            "version_id": "",
                            "start": None,
                            "end": None,
                            "text": absent,
                        },
                        answerable=False,
                        evidence=[],
                    )
                )

    # Deterministic gate: drop every mechanically flagged item, count by reason.
    by_version = {str(e["revision_id"]): _version_text(root, e) for e in manifest["entries"]}
    clean: list[dict[str, object]] = []
    dropped: Counter[str] = Counter()
    for item in items:
        item_span = cast(dict[str, Any], item["answer_span"])
        text = by_version.get(str(item_span.get("version_id")), "")
        issues = check_item(item, text)
        if issues:
            dropped.update(issues)
            continue
        clean.append(item)

    rng.shuffle(clean)
    chosen = clean[:target]
    for index, item in enumerate(chosen, start=1):
        item["id"] = f"q-{index:04d}"

    # Final independent verification (never trust the generation path alone).
    for item in chosen:
        if item["answerable"]:
            item_span = cast(dict[str, Any], item["answer_span"])
            text = by_version[str(item_span["version_id"])]
            if text[int(item_span["start"]) : int(item_span["end"])] != item_span["text"]:
                raise RuntimeError(f"span not reproducible for {item['id']}")
            if item["template_id"] != "first_version_with" and str(item["gold_answer"]) not in str(
                item_span["text"]
            ):
                raise RuntimeError(f"gold answer outside span for {item['id']}")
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
        "deterministic_checks": {
            "checked": len(items),
            "dropped": sum(dropped.values()),
            "by_reason": dict(dropped),
        },
        "questions": chosen,
    }
    out.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return {
        "generated": len(items),
        "written": len(chosen),
        "strata": payload["strata"],
        "dropped": dict(dropped),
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

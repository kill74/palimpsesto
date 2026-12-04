"""Diff semantic evaluation (Fase 2 §13 + task).

Precision / recall / F1 per change type + section-alignment accuracy over
annotated version pairs. Seeds fixed. Starts with the synthetic section-5
example (férias v1->v2, v2->v3) + a reformulation case + added/removed.

Runnable WITHOUT Ollama: classification evaluation uses a deterministic
`FakeNLI` so `python benchmark/eval_diff.py` reproduces offline.

Usage:
    python benchmark/eval_diff.py
"""

from __future__ import annotations

import asyncio
import json
import random
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from palimpsesto.llm.nli import FakeNLI, NLIResult
from palimpsesto.temporal.align import Section, align_sections
from palimpsesto.temporal.classify import ChangeType, classify_change

SEED = 42
ALL_TYPES = [t.value for t in ChangeType]


@dataclass
class AnnotatedPair:
    """A gold-annotated classification case."""

    old_text: str | None
    new_text: str | None
    gold_type: str
    label: str = ""


@dataclass
class AnnotatedVersionPair:
    """A gold-annotated version pair for alignment evaluation."""

    sections_a: list[Section]
    sections_b: list[Section]
    gold_pairs: list[tuple[int, int]]  # (index_a, index_b) aligned
    gold_added: list[int] = field(default_factory=list)  # indices in b
    gold_removed: list[int] = field(default_factory=list)  # indices in a


def _sec(title: str, text: str, index: int, embedding: list[float] | None = None) -> Section:
    return Section(title=title, text=text, index=index, embedding=embedding, chunk_ids=[])


def synthetic_classification_pairs() -> list[AnnotatedPair]:
    """Gold classification pairs incl. section-5 férias examples + reformulation."""
    return [
        # section 5: férias v1->v2  22 -> 25 alterada
        AnnotatedPair(
            "O período de férias corresponde a 22 dias úteis.",
            "O período de férias corresponde a 25 dias úteis.",
            ChangeType.ALTERADA_NO_SIGNIFICADO.value,
            "ferias_v1_v2_days",
        ),
        # section 5: férias v2->v3  adição por antiguidade
        AnnotatedPair(
            "O período de férias corresponde a 25 dias úteis.",
            "O período de férias corresponde a 25 dias úteis. "
            "Acresce 1 dia de férias por cada 5 anos de antiguidade.",
            ChangeType.ALTERADA_NO_SIGNIFICADO.value,
            "ferias_v2_v3_seniority",
        ),
        # inalterada
        AnnotatedPair(
            "As férias são gozadas mediante aprovação.",
            "As férias são gozadas mediante aprovação.",
            ChangeType.INALTERADA.value,
            "unchanged",
        ),
        # inalterada com whitespace diferente
        AnnotatedPair(
            "Texto  Igual.",
            "texto igual.",
            ChangeType.INALTERADA.value,
            "unchanged_normalize",
        ),
        # reformulada mesmo significado (NLI bidirectional entailment)
        AnnotatedPair(
            "Os trabalhadores têm direito a 22 dias.",
            "Cada trabalhador usufrui de 22 dias.",
            ChangeType.REFORMULADA_MESMO_SIGNIFICADO.value,
            "reformulated",
        ),
        # added
        AnnotatedPair(None, "Secção nova sobre segurança.", ChangeType.ADICIONADA.value, "added"),
        # removed
        AnnotatedPair("Secção antiga removida.", None, ChangeType.REMOVIDA.value, "removed"),
        # negation change
        AnnotatedPair(
            "é permitido faltar",
            "não é permitido faltar",
            ChangeType.ALTERADA_NO_SIGNIFICADO.value,
            "negation",
        ),
        # date change
        AnnotatedPair(
            "em vigor desde 2024-09-01",
            "em vigor desde 2024-10-01",
            ChangeType.ALTERADA_NO_SIGNIFICADO.value,
            "date",
        ),
    ]


def synthetic_version_pairs() -> list[AnnotatedVersionPair]:
    """Gold alignment pairs (section-5 style)."""
    return [
        AnnotatedVersionPair(
            sections_a=[_sec("S1", "a", 0, [1.0, 0.0]), _sec("S2", "b", 1, [0.0, 1.0])],
            sections_b=[_sec("S1", "a2", 0, [1.0, 0.05]), _sec("S2", "b2", 1, [0.05, 1.0])],
            gold_pairs=[(0, 0), (1, 1)],
        ),
        AnnotatedVersionPair(
            sections_a=[_sec("A", "x", 0, [1.0, 0.0]), _sec("B", "y", 1, [0.0, 1.0])],
            sections_b=[
                _sec("A", "x2", 0, [1.0, 0.0]),
                _sec("B", "y2", 1, [0.0, 1.0]),
                _sec("C", "z", 2, [1.0, 1.0]),
            ],
            gold_pairs=[(0, 0), (1, 1)],
            gold_added=[2],
        ),
    ]


def load_gold_yaml(path) -> list[AnnotatedPair]:
    """Load gold classification pairs from benchmark/data/diff_gold.yaml.

    Maps each gold_change in a pair to classification cases (extracting
    old/new text from matching aligned sections when possible).
    """
    import yaml

    with Path(path).open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    pairs = data.get("pairs", []) if isinstance(data, dict) else []
    out: list[AnnotatedPair] = []
    for vp in pairs:
        sa = vp.get("sections_a", [])
        sb = vp.get("sections_b", [])
        title = vp.get("gold_changes", [{}])[0].get("section", "")
        next(
            (x.get("text") for x in sa if x.get("title") == title),
            sa[0].get("text") if sa else None,
        )
        next(
            (x.get("text") for x in sb if x.get("title") == title),
            sb[0].get("text") if sb else None,
        )
        # added / removed
        for gc in vp.get("gold_changes", []):
            ct = gc.get("change_type", "inalterada")
            sec = gc.get("section", title)
            old_t = next((x.get("text") for x in sa if x.get("title") == sec), None)
            new_t = next((x.get("text") for x in sb if x.get("title") == sec), None)
            if ct == "adicionada":
                old_t = None
            if ct == "removida":
                new_t = None
            if ct == "inalterada" and old_t is None and new_t is None:
                old_t = next((x.get("text") for x in sa if x.get("title") == sec), old_t)
                new_t = next((x.get("text") for x in sb if x.get("title") == sec), new_t)
            out.append(AnnotatedPair(old_t, new_t, ct, vp.get("id", "")))
    return out


def _prf(tp: int, fp: int, fn: int) -> tuple[float | None, float | None, float | None]:
    """Precision/recall/F1; N/A (None) when no cases for a type (not 0.0)."""
    if tp + fp == 0 and tp + fn == 0:
        return None, None, None
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * p * r / (p + r) if (p + r) else 0.0
    return p, r, f1


async def evaluate_classification(pairs: list[AnnotatedPair]) -> dict:
    """Per-type precision/recall/F1 + accuracy."""
    # NLI backend selection (--nli real|fake). fake default for offline CI.
    nli = _nli_for_eval

    tp: dict[str, int] = defaultdict(int)
    fp: dict[str, int] = defaultdict(int)
    fn: dict[str, int] = defaultdict(int)
    correct = 0

    for pair in pairs:
        pred = (await classify_change(pair.old_text, pair.new_text, nli)).change_type.value
        if pred == pair.gold_type:
            tp[pair.gold_type] += 1
            correct += 1
        else:
            fp[pred] += 1
            fn[pair.gold_type] += 1

    per_type = {}
    for t in ALL_TYPES:
        p, r, f1 = _prf(tp[t], fp[t], fn[t])
        per_type[t] = {
            "precision": round(p, 4),
            "recall": round(r, 4),
            "f1": round(f1, 4),
            "tp": tp[t],
            "fp": fp[t],
            "fn": fn[t],
        }

    total = len(pairs)
    return {
        "per_type": per_type,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "n": total,
    }


def evaluate_alignment(pairs: list[AnnotatedVersionPair]) -> dict:
    """Section-alignment accuracy."""
    aligned_correct = 0
    aligned_pred = 0
    added_pred = 0
    removed_pred = 0
    gold_aligned = 0
    gold_added = 0
    gold_removed = 0

    for vp in pairs:
        matches = align_sections(vp.sections_a, vp.sections_b)
        pred_pairs = {
            (m.section_a.index, m.section_b.index)
            for m in matches
            if m.status == "aligned" and m.section_a and m.section_b
        }
        pred_added = {m.section_b.index for m in matches if m.status == "added" and m.section_b}
        pred_removed = {m.section_a.index for m in matches if m.status == "removed" and m.section_a}

        gold = set(vp.gold_pairs)
        gold_aligned += len(gold)
        gold_added += len(vp.gold_added)
        gold_removed += len(vp.gold_removed)

        aligned_correct += len(pred_pairs & gold)
        aligned_pred += len(pred_pairs)
        added_pred += len(pred_added & set(vp.gold_added))
        removed_pred += len(pred_removed & set(vp.gold_removed))

    def acc(c: int, total: int) -> float | None:
        """Accuracy; N/A (None) when no cases (not 0.0, not 1.0)."""
        return round(c / total, 4) if total else None

    return {
        "aligned_accuracy": acc(aligned_correct, max(gold_aligned, aligned_pred, 1)),
        "added_accuracy": acc(added_pred, gold_added),
        "removed_accuracy": acc(removed_pred, gold_removed),
        "n": len(pairs),
    }


async def run_eval(gold_path: str | None = None, nli_mode: str = "fake") -> dict:
    """CLI entry point."""
    random.seed(SEED)
    global _nli_for_eval
    _nli_for_eval, nli_label = _build_nli(nli_mode)
    pairs = load_gold_yaml(gold_path) if gold_path else synthetic_classification_pairs()
    cls = await evaluate_classification(pairs)
    align = evaluate_alignment(synthetic_version_pairs())
    return {
        "seed": SEED,
        "nli": nli_label,
        "classification": cls,
        "alignment": align,
        "gold": gold_path or "synthetic",
    }


def _build_nli(nli_mode: str):
    """--nli real|fake (default fake for offline CI)."""
    if nli_mode == "real":
        from palimpsesto.config import settings
        from palimpsesto.llm.nli import build_nli_classifier

        nli = build_nli_classifier(backend=settings.nli_backend, model=settings.nli_model)
        return nli, f"real({settings.nli_backend}/{nli.model})"
    return FakeNLI(default=NLIResult(label="entailment", score=0.95)), "fake"


_nli_for_eval: object = FakeNLI(default=NLIResult(label="entailment", score=0.95))


def _fmt_f1(t: str, m: dict) -> None:
    def fmt(v):
        return "N/A" if v is None else f"{v:.3f}"

    print(f"  {t:32s} F1={fmt(m['f1'])} P={fmt(m['precision'])} R={fmt(m['recall'])}")


def main() -> None:
    """CLI entry point."""
    import sys

    gold = None
    nli_mode = "fake"
    args = sys.argv[1:]
    positional = []
    i = 0
    while i < len(args):
        if args[i] == "--nli" and i + 1 < len(args):
            nli_mode = args[i + 1]
            i += 2
            continue
        positional.append(args[i])
        i += 1
    gold = positional[0] if positional else None
    metrics = asyncio.run(run_eval(gold, nli_mode))
    print(json.dumps(metrics, ensure_ascii=False, indent=2))

    print("\nPer-type F1:")
    for t, m in metrics["classification"]["per_type"].items():
        _fmt_f1(t, m)
    print(f"\nClassification accuracy: {metrics['classification']['accuracy']:.3f}")
    print(f"Alignment accuracy:      {metrics['alignment']['aligned_accuracy']:.3f}")


if __name__ == "__main__":
    main()

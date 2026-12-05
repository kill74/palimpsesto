"""Independent contradiction/change miner (DA2).

Deliberately **does not import** Palimpsesto's aligner or NLI: candidates are
extracted with `difflib` over sentences of consecutive real versions, then
classified by transparent, hand-authored rules. Labels are proposals only
(`auto_proposed`); nothing here counts toward B8.
"""

from __future__ import annotations

import difflib
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

# Change-type classifiers (ordered; first match wins).
_NUMBERS = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")
_DATES = re.compile(
    r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b|\b(?:janeiro|fevereiro|março|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\b",
    re.IGNORECASE,
)
_NEGATION = re.compile(r"\b(não|nunca|jamais|nem|nada|sem)\b", re.IGNORECASE)
_MODALITY = re.compile(
    r"\b(pode|podem|deve|devem|é obrigatório|é proibido|obrigatório|proibido|permite|exige)\b",
    re.IGNORECASE,
)
_ENTITIES = re.compile(
    r"\b(Associação|Conselho|Universidade|Comissão|Ministério|Portugal|Brasil|Espanha|França|Itália|Alemanha)\b"
)


@dataclass(frozen=True)
class Candidate:
    """One mined sentence-level change candidate with provenance."""

    id: str
    premise: str
    hypothesis: str
    doc_id: str
    version_pair: tuple[str, str]
    change_type: str
    evidence: dict[str, str]
    proposed_label: str
    label_source: str = "auto_proposed"
    verified: bool = False
    annotator: None = None


def sentences(text: str) -> list[str]:
    """Split text into sentence-like units (simple, documented method)."""
    cleaned = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    cleaned = re.sub(r"\s+", " ", cleaned)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ])", cleaned)
    return [p.strip() for p in parts if len(p.strip()) >= 10]


def classify(premise: str, hypothesis: str) -> str:
    """Classify a change by transparent rules (first match wins).

    Args:
        premise: Text at the older version.
        hypothesis: Text at the newer version.

    Returns:
        One of the documented change types.
    """
    if premise == hypothesis:
        return "cosmetic"
    if _NUMBERS.findall(premise) != _NUMBERS.findall(hypothesis):
        return "numeric_change"
    if _DATES.findall(premise) != _DATES.findall(hypothesis):
        return "date_change"
    if bool(_NEGATION.search(premise)) != bool(_NEGATION.search(hypothesis)):
        return "negation_flip"
    if _MODALITY.findall(premise) != _MODALITY.findall(hypothesis):
        return "modality_change"
    if _ENTITIES.findall(premise) != _ENTITIES.findall(hypothesis):
        return "entity_swap"
    if not hypothesis.strip():
        return "deletion"
    if not premise.strip():
        return "addition"
    ratio = difflib.SequenceMatcher(None, premise, hypothesis).ratio()
    return "rewording_only" if ratio >= 0.55 else "cosmetic"


def cross_section_pair(
    premise: str, hypothesis: str, *, doc_id: str, rev_a: str, rev_b: str, url: str
) -> Candidate:
    """Build an unrelated cross-section pair (negative control)."""
    return Candidate(
        id=f"cross-{doc_id}-{rev_a}-{rev_b}",
        premise=premise,
        hypothesis=hypothesis,
        doc_id=doc_id,
        version_pair=(rev_a, rev_b),
        change_type="unrelated",
        evidence={
            "old_revision": rev_a,
            "new_revision": rev_b,
            "permalink": url,
            "note": "sentences from different sections/documents; negative control",
        },
        proposed_label="neutral",
    )


def _propose(change_type: str) -> str:
    """Propose a label for human review (never written as verified)."""
    if change_type in {
        "numeric_change",
        "date_change",
        "negation_flip",
        "modality_change",
        "entity_swap",
    }:
        return "contradiction"
    if change_type == "deletion":
        return "neutral"
    return "neutral"


def mine_pair(
    premise_text: str,
    hypothesis_text: str,
    *,
    doc_id: str,
    old_rev: str,
    new_rev: str,
    evidence_extra: dict[str, str] | None = None,
) -> list[Candidate]:
    """Align consecutive versions and emit change candidates.

    Args:
        premise_text: Older version text.
        hypothesis_text: Newer version text.
        doc_id: Stable document id.
        old_rev: Older revision id.
        new_rev: Newer revision id.
        evidence_extra: Optional extra provenance fields (edit summary, URL).

    Returns:
        Candidates with `label_source=auto_proposed`.
    """
    before, after = sentences(premise_text), sentences(hypothesis_text)
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    out: list[Candidate] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        left = before[i1:i2]
        right = after[j1:j2]
        n = max(len(left), len(right))
        for k in range(n):
            premise = left[k] if k < len(left) else ""
            hypothesis = right[k] if k < len(right) else ""
            kind = classify(premise, hypothesis)
            # Cosmetic edits are kept as explicit non-contradiction controls.
            evidence = {
                "old_revision": old_rev,
                "new_revision": new_rev,
                **(evidence_extra or {}),
            }
            out.append(
                Candidate(
                    id=f"cand-{doc_id}-{old_rev}-{new_rev}-{i1}-{j1}-{k}",
                    premise=premise,
                    hypothesis=hypothesis,
                    doc_id=doc_id,
                    version_pair=(old_rev, new_rev),
                    change_type=kind,
                    evidence=evidence,
                    proposed_label=_propose(kind),
                )
            )
    return out


def stratify(
    candidates: list[Candidate], n: int, seed: int, *, per_type: int | None = None
) -> list[Candidate]:
    """Seeded stratified sample by change type; deterministic.

    Args:
        candidates: Full mined pool.
        n: Target sample size.
        seed: RNG seed.
        per_type: Optional cap per change type.

    Returns:
        A deterministic stratified sample.
    """
    rng = random.Random(seed)
    grouped: dict[str, list[Candidate]] = {}
    for cand in candidates:
        grouped.setdefault(cand.change_type, []).append(cand)
    sample: list[Candidate] = []
    types = sorted(grouped)
    per = per_type or max(1, n // max(1, len(types)))
    for kind in types:
        group = list(grouped[kind])
        rng.shuffle(group)
        sample.extend(group[:per])
    if len(sample) < n:
        chosen = {c.id for c in sample}
        rest = [c for c in candidates if c.id not in chosen]
        rng.shuffle(rest)
        sample.extend(rest[: n - len(sample)])
    rng.shuffle(sample)
    return sample[:n]


def to_dict(cand: Candidate) -> dict[str, Any]:
    """Serialize a candidate for the YAML draft (no verified labels)."""
    return {
        "id": cand.id,
        "premise": cand.premise,
        "hypothesis": cand.hypothesis,
        "doc_id": cand.doc_id,
        "version_pair": list(cand.version_pair),
        "change_type": cand.change_type,
        "evidence": cand.evidence,
        "proposed_label": cand.proposed_label,
        "label_source": cand.label_source,
        "verified": cand.verified,
        "annotator": cand.annotator,
    }


def write_draft(
    candidates: list[Candidate], path: Path, *, seed: int, strata: dict[str, int]
) -> None:
    """Write the candidate draft; never writes a gold file."""
    payload = {
        "version": 1,
        "seed": seed,
        "note": "DRAFT candidates for human review. NOT gold. NOT B8. label_source=auto_proposed.",
        "strata": strata,
        "items": [to_dict(c) for c in candidates],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")

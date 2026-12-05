"""Strict / majority aggregation policy (LS2)."""

from __future__ import annotations

from dataclasses import dataclass

STRICT = "strict"
MAJORITY = "majority"
VALID_LABELS = ("contradiction", "entailment", "neutral")
GOOD_CONFIDENCE = ("medium", "high")


@dataclass(frozen=True)
class Annotation:
    """One annotator's structured annotation."""

    annotator: str
    label: str
    confidence: str = "medium"
    evidence_premise: str = ""
    evidence_hypothesis: str = ""
    rationale: str = ""


@dataclass(frozen=True)
class Aggregation:
    """Aggregated silver outcome with full disagreement recorded."""

    tier: str  # llm_silver | needs_human
    label: str | None
    votes: tuple[Annotation, ...]
    reason: str


def _config(annotator: str) -> str:
    """Annotator configuration key (model@version + prompt id)."""
    return annotator


def aggregate(votes: list[Annotation], policy: str = STRICT) -> Aggregation:
    """Aggregate annotations.

    Strict (default): `llm_silver` only if >=2 distinct annotator configs all
    agree on the same non-`unclear` label and none is `low` confidence.
    Majority (sensitivity only): a label with > half the votes (still needs
    >=2 configs and no `low`-only majority) yields silver.
    """
    if not votes:
        return Aggregation("needs_human", None, (), "no votes")
    configs = {_config(v.annotator) for v in votes}
    real = [v for v in votes if v.label != "unclear"]
    has_unclear = any(v.label == "unclear" for v in votes)

    if policy == MAJORITY and not has_unclear:
        counts = {lab: sum(1 for v in real if v.label == lab) for lab in VALID_LABELS}
        label, top = max(counts.items(), key=lambda kv: kv[1])
        if top > len(votes) / 2 and len(configs) >= 2 and top >= 2:
            return Aggregation("llm_silver", label, tuple(votes), "majority policy")
        return Aggregation("needs_human", None, tuple(votes), "no majority")
    # strict policy (also default when an unclear is present)
    if len(configs) < 2:
        return Aggregation("needs_human", None, tuple(votes), "needs >=2 annotator configurations")
    if has_unclear or len(real) != len(votes):
        return Aggregation("needs_human", None, tuple(votes), "unclear present")
    labels = {v.label for v in real}
    if len(labels) != 1 or next(iter(labels)) not in VALID_LABELS:
        return Aggregation("needs_human", None, tuple(votes), "disagreement")
    if any(v.confidence == "low" for v in votes):
        return Aggregation("needs_human", None, tuple(votes), "low confidence present")
    if any(v.confidence not in GOOD_CONFIDENCE for v in votes):
        return Aggregation("needs_human", None, tuple(votes), "confidence not medium/high")
    return Aggregation("llm_silver", real[0].label, tuple(votes), "all annotators agree (strict)")

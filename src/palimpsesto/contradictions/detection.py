"""Contradiction detection with three configurable modes (RQ2 ablation).

Modes (`DetectionMode`):

- `nli_only`: symmetric NLI (A->B and B->A, max contradiction score
  decides) — the numeric rule is computed for reporting but ignored
  for the decision and the score.
- `rules_only`: deterministic numeric conflict only; no NLI, works
  without any model, and reports `nli_status="ok"` ("not needed",
  which is deliberately distinct from "unavailable").
- `hybrid` (default): contradiction iff symmetric NLI reaches
  `threshold` OR the numeric rule fires; `score` is then
  `max(nli_max_contradiction, 1.0 if rule_conflict else 0.0)` — note a
  rule-only hit scores a full 1.0 regardless of evidence strength.

Failure honesty: NLI unavailable in `nli_only`/`hybrid` (no classifier
or a non-`ok` result status) is an EXPLICIT ERROR (`error=True`,
`nli_status="unavailable"`, `is_contradiction=False`), NEVER a clean
"0 contradictions" — callers must not persist or report it as a
negative verdict. `signals` records what fired (`nli_contradiction`,
`nli_symmetric` when both directions contradict, `numeric_conflict`,
`nli_unavailable`).

Hard negative (must NOT fire): "22 dias de férias" vs "22 dias de
baixa" — same number, different grandeza. The rule enforces this only
where the numbers actually match and via the caller-supplied
`similarity` gate (see `rule_numeric_conflict` for the exact, narrower
guarantee the code provides).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal

from palimpsesto.llm.nli import UNAVAILABLE, NLIClassifier, NLIResult
from palimpsesto.temporal.classify import (
    _numeric_key,  # noqa: PLC2701 - reuse numeric canonicalizer
    extract_numbers_and_dates,
)

logger = logging.getLogger(__name__)

DetectionMode = Literal["nli_only", "rules_only", "hybrid"]
DEFAULT_DETECTION_MODE: DetectionMode = "hybrid"
DEFAULT_CONTRADICTION_THRESHOLD = 0.5


@dataclass
class ContradictionResult:
    """Detection outcome for one pair of texts.

    When `error` is True (`nli_status="unavailable"`), `is_contradiction`
    is False but carries NO negative meaning — the pair was not
    classified. `score` semantics depend on mode (see module
    docstring); `nli_score_ab`/`nli_score_ba` are the raw directional
    scores even when their labels are not contradictions.
    """

    is_contradiction: bool
    score: float = 0.0
    mode: str = DEFAULT_DETECTION_MODE
    nli_ab: str | None = None
    nli_ba: str | None = None
    nli_score_ab: float | None = None
    nli_score_ba: float | None = None
    nli_status: str = "ok"  # ok | unavailable
    rule_conflict: bool = False
    signals: list[str] = field(default_factory=list)
    error: bool = False
    error_message: str | None = None


def rule_numeric_conflict(
    text_a: str, text_b: str, similarity: float | None = None, sim_threshold: float = 0.3
) -> bool:
    """Deterministic numeric-conflict rule: differing numbers, similar context.

    The grandeza/context sameness is NOT established by overlapping
    words inside this function; it is delegated to the caller's
    `similarity` (chunk embedding cosine). The rule abstains when
    `similarity` is below `sim_threshold` OR unknown (`None`): an
    unscorable pair must not fire on numbers alone (unrelated texts
    with different numbers are not contradictions).

    Args:
        text_a: First text.
        text_b: Second text.
        similarity: Caller-supplied pair similarity, or `None` (unknown
            context -> abstain).
        sim_threshold: Minimum `similarity` for the rule to fire.

    Returns:
        True when both texts carry numeric tokens, their canonical
        numeric multisets differ, and the similarity gate passes.
        Equal numbers — the "22 dias de férias" vs "22 dias de
        baixa" hard negative — never fire.
    """
    nums_a = _numeric_key(extract_numbers_and_dates(text_a))
    nums_b = _numeric_key(extract_numbers_and_dates(text_b))
    if not nums_a or not nums_b:
        return False
    if nums_a == nums_b:
        return False  # same numbers -> not a numeric conflict
    return similarity is not None and similarity >= sim_threshold


async def _symmetric_nli(
    text_a: str, text_b: str, nli: NLIClassifier
) -> tuple[NLIResult, NLIResult]:
    """Run NLI in both directions (contradiction is a symmetric relation).

    Args:
        text_a: First text.
        text_b: Second text.
        nli: Classifier with an async `predict(premise, hypothesis)`.

    Returns:
        `(predict(a, b), predict(b, a))` in that order — a single
        direction is not trusted because NLI models are directional in
        practice even though contradiction is not.
    """
    ab = await nli.predict(text_a, text_b)
    ba = await nli.predict(text_b, text_a)
    return ab, ba


async def detect_pair(
    text_a: str,
    text_b: str,
    nli: NLIClassifier | None = None,
    mode: DetectionMode = DEFAULT_DETECTION_MODE,
    similarity: float | None = None,
    threshold: float = DEFAULT_CONTRADICTION_THRESHOLD,
) -> ContradictionResult:
    """Detect whether two texts contradict, per the module-docstring modes.

    Args:
        text_a: First text.
        text_b: Second text.
        nli: NLI classifier; may be `None` only for `rules_only`.
            In NLI modes, `None` (or a non-`ok` result status) yields
            an explicit-error result, never a negative verdict.
        mode: `nli_only` / `rules_only` / `hybrid` (default `hybrid`).
        similarity: Optional pair similarity gating the numeric rule.
        threshold: Minimum symmetric contradiction score for the NLI
            verdict (directional scores count only when their label
            is `contradiction`).

    Returns:
        `ContradictionResult` with decision, mode-specific score,
        directional NLI labels/scores (NLI modes), the numeric-rule
        flag, firing `signals`, and error state. In `nli_only` the
        rule flag/signals are still reported but do not affect the
        decision or score.
    """
    signals: list[str] = []

    # ---- rules-only path (no NLI needed; status "ok" means exactly that) ----
    if mode == "rules_only":
        conflict = rule_numeric_conflict(text_a, text_b, similarity)
        if conflict:
            signals.append("numeric_conflict")
        return ContradictionResult(
            is_contradiction=conflict,
            score=1.0 if conflict else 0.0,
            mode="rules_only",
            rule_conflict=conflict,
            signals=signals,
            nli_status="ok",  # no NLI needed; not unavailable
        )

    # ---- NLI paths ----
    if nli is None:
        return ContradictionResult(
            is_contradiction=False,  # NOT "no contradictions"; explicit error
            score=0.0,
            mode=mode,
            nli_status=UNAVAILABLE,
            error=True,
            error_message="NLI classifier unavailable; cannot classify (nli_status=unavailable)",
            signals=["nli_unavailable"],
        )

    ab, ba = await _symmetric_nli(text_a, text_b, nli)

    nli_available = ab.nli_status == "ok" and ba.nli_status == "ok"
    if not nli_available:
        return ContradictionResult(
            is_contradiction=False,  # NOT "0 contradictions"; explicit error
            score=0.0,
            mode=mode,
            nli_status=UNAVAILABLE,
            error=True,
            error_message="NLI unavailable; cannot classify (nli_status=unavailable)",
            signals=["nli_unavailable"],
        )

    contra_ab = ab.score if ab.label == "contradiction" else 0.0
    contra_ba = ba.score if ba.label == "contradiction" else 0.0
    nli_max = max(contra_ab, contra_ba)
    nli_contradiction = nli_max >= threshold
    if nli_contradiction:
        signals.append("nli_contradiction")
    if contra_ab > 0 and contra_ba > 0:
        signals.append("nli_symmetric")

    rule_conflict = rule_numeric_conflict(text_a, text_b, similarity)
    if rule_conflict:
        signals.append("numeric_conflict")

    # hybrid combination; nli_only ignores rule
    if mode == "nli_only":
        is_contradiction = nli_contradiction
        score = nli_max
        final_mode = "nli_only"
    else:  # hybrid
        is_contradiction = nli_contradiction or rule_conflict
        score = max(nli_max, 1.0 if rule_conflict else 0.0)
        final_mode = "hybrid"

    return ContradictionResult(
        is_contradiction=is_contradiction,
        score=score,
        mode=final_mode,
        nli_ab=ab.label,
        nli_ba=ba.label,
        nli_score_ab=ab.score,
        nli_score_ba=ba.score,
        nli_status="ok",
        rule_conflict=rule_conflict,
        signals=signals,
    )


__all__ = [
    "DEFAULT_CONTRADICTION_THRESHOLD",
    "DEFAULT_DETECTION_MODE",
    "ContradictionResult",
    "DetectionMode",
    "detect_pair",
    "rule_numeric_conflict",
]

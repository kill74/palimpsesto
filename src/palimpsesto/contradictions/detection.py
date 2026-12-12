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
from functools import lru_cache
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
    return _keys_conflict(
        _numeric_signature(text_a), _numeric_signature(text_b), similarity, sim_threshold
    )


@lru_cache(maxsize=4096)
def _numeric_signature(text: str) -> tuple[str, ...]:
    """Memoized sorted canonical numeric tokens of one text.

    Candidate scans fan out (one chunk appears in many pairs), so the
    number/date extraction + canonicalization is computed once per
    distinct text and reused; bounded like the service NLI cache.

    Args:
        text: Text to scan.

    Returns:
        Sorted tuple of `_canonical_number` forms (see `_numeric_key`).
    """
    return tuple(_numeric_key(extract_numbers_and_dates(text)))


def _keys_conflict(
    nums_a: tuple[str, ...],
    nums_b: tuple[str, ...],
    similarity: float | None,
    sim_threshold: float = 0.3,
) -> bool:
    """Numeric-conflict decision over precomputed signatures.

    Args:
        nums_a: Canonical numeric signature of the first text.
        nums_b: Canonical numeric signature of the second text.
        similarity: Caller-supplied pair similarity, or `None` (abstain).
        sim_threshold: Minimum `similarity` for the rule to fire.

    Returns:
        True when both signatures are non-empty, differ, and the
        similarity gate passes (see `rule_numeric_conflict`).
    """
    if not nums_a or not nums_b:
        return False
    if nums_a == nums_b:
        return False  # same numbers -> not a numeric conflict
    return similarity is not None and similarity >= sim_threshold


def combine_symmetric(
    ab: NLIResult,
    ba: NLIResult,
    threshold: float,
    mode: DetectionMode,
    rule_conflict: bool,
) -> ContradictionResult:
    """Combine directional NLI verdicts + numeric rule into one result.

    Single home for the symmetric-combine logic shared by `detect_pair`
    and the batched scan in `contradictions.service`: contradiction
    scores count only from directions labelled `contradiction`, the
    max decides against `threshold`, both-directions-positive adds the
    `nli_symmetric` signal, and `nli_only` ignores the rule for the
    decision/score (still reporting its flag/signals) while `hybrid`
    ORs it in at score 1.0.

    Args:
        ab: A->B NLI result (assumed available; callers handle the
            unavailable case explicitly before combining).
        ba: B->A NLI result (assumed available).
        threshold: Minimum symmetric contradiction score to fire.
        mode: `nli_only` or `hybrid` (any non-`nli_only` value combines
            as hybrid, matching both callers).
        rule_conflict: Precomputed `rule_numeric_conflict` verdict.

    Returns:
        The combined `ContradictionResult` with firing `signals` in
        `nli_contradiction`, `nli_symmetric`, `numeric_conflict` order.
    """
    signals: list[str] = []
    contra_ab = ab.score if ab.label == "contradiction" else 0.0
    contra_ba = ba.score if ba.label == "contradiction" else 0.0
    nli_max = max(contra_ab, contra_ba)
    if nli_max >= threshold:
        signals.append("nli_contradiction")
    if contra_ab > 0 and contra_ba > 0:
        signals.append("nli_symmetric")
    if rule_conflict:
        signals.append("numeric_conflict")
    if mode == "nli_only":
        is_contradiction = nli_max >= threshold
        score = nli_max
    else:
        is_contradiction = nli_max >= threshold or rule_conflict
        score = max(nli_max, 1.0 if rule_conflict else 0.0)
    return ContradictionResult(
        is_contradiction=is_contradiction,
        score=score,
        mode=mode,
        nli_ab=ab.label,
        nli_ba=ba.label,
        nli_score_ab=ab.score,
        nli_score_ba=ba.score,
        nli_status="ok",
        rule_conflict=rule_conflict,
        signals=signals,
    )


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

    rule_conflict = rule_numeric_conflict(text_a, text_b, similarity)
    return combine_symmetric(ab, ba, threshold, mode, rule_conflict)


__all__ = [
    "DEFAULT_CONTRADICTION_THRESHOLD",
    "DEFAULT_DETECTION_MODE",
    "ContradictionResult",
    "DetectionMode",
    "combine_symmetric",
    "detect_pair",
    "rule_numeric_conflict",
]

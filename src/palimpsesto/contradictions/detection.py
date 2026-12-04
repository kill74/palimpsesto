"""Contradiction detection with three configurable modes (RQ2 ablation).

Modes (`detection_mode`):
- `nli_only`: NLIClassifier. SYMMETRIC contradiction: run A->B and B->A,
  use max contradiction score. Split into sentences if over model limit.
- `rules_only`: deterministic numeric conflict between similar sentences
  (same grandeza, different values). No NLI; works without any model.
- `hybrid`: combination (documented below).

NLI UNAVAILABLE in `nli_only`/`hybrid` = EXPLICIT ERROR (`nli_status=
unavailable`, `error=True`), NEVER "0 contradictions". `rules_only` runs
without NLI and reports `mode="rules_only"`.

Hybrid rule (documented): `is_contradiction` iff
  `nli_contradiction AND score>=threshold` OR `rule_conflict`,
where `nli_contradiction` is symmetric-NLI contradiction. `score` =
max(nli_max_contradiction, rule_score(1.0)). `signals` lists what fired.

Hard negative (must NOT fire): "22 dias de férias" vs "22 dias de baixa"
— same number, different grandeza, no numeric conflict.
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
    """Detection result for one pair."""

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
    """Deterministic numeric conflict: similar context, different numbers for same grandeza.

    Conservative: requires numeric tokens differ AND textual similarity high.
    Hard negative (same number, different grandeza) -> False.
    """
    nums_a = _numeric_key(extract_numbers_and_dates(text_a))
    nums_b = _numeric_key(extract_numbers_and_dates(text_b))
    if not nums_a or not nums_b:
        return False
    if nums_a == nums_b:
        return False  # same numbers -> not a numeric conflict
    return not (similarity is not None and similarity < sim_threshold)


async def _symmetric_nli(
    text_a: str, text_b: str, nli: NLIClassifier
) -> tuple[NLIResult, NLIResult]:
    """NLI treating contradiction as symmetric (both directions)."""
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
    """Detect contradiction for one pair. Symmetric NLI; conservative."""
    signals: list[str] = []

    # ---- rules-only path (no NLI) ----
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

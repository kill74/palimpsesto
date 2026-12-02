"""Contradictions package (Phase 3)."""

from palimpsesto.contradictions.candidates import (
    CandidateChunk,
    CandidatePair,
    CandidateResult,
    find_candidates,
)
from palimpsesto.contradictions.detection import (
    ContradictionResult,
    DetectionMode,
    detect_pair,
    rule_numeric_conflict,
)
from palimpsesto.contradictions.service import ContradictionService, ScanResult
from palimpsesto.contradictions.states import (
    InvalidTransitionError,
    assert_transition,
    can_transition,
    reopen,
    transition,
)

__all__ = [
    "CandidateChunk",
    "CandidatePair",
    "CandidateResult",
    "ContradictionResult",
    "ContradictionService",
    "DetectionMode",
    "InvalidTransitionError",
    "ScanResult",
    "assert_transition",
    "can_transition",
    "detect_pair",
    "find_candidates",
    "reopen",
    "rule_numeric_conflict",
    "transition",
]

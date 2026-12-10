"""Temporal package: version diffing and supersedes detection.

Public surface is the analyzer API (`TemporalAnalyzer`, `Change`,
`DiffResult`, `TemporalError`); alignment, classification, and
summarization internals live in `align`, `classify`, and `summarize`
and are imported directly by the analyzer (and by tests).
"""

from palimpsesto.temporal.analyzer import (
    Change,
    DiffResult,
    TemporalAnalyzer,
    TemporalError,
)

__all__ = ["Change", "DiffResult", "TemporalAnalyzer", "TemporalError"]

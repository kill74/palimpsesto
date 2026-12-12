"""Tests for the human annotation CLI (DA5). State machine only; no human data."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.data.annotate import (
    AnnotationError,
    apply_review,
    kappa_humans,
    load_state,
    order_items,
    progress,
    save_state,
    undo,
    write_gold,
)

ITEMS = [
    {
        "id": "c1",
        "premise": "A" * 40,
        "hypothesis": "B" * 40,
        "doc_id": "wiki:1",
        "evidence": {"old_revision": "1"},
        "proposed_label": "contradiction",
        "label_source": "auto_proposed",
    },
    {
        "id": "c2",
        "premise": "C" * 40,
        "hypothesis": "D" * 40,
        "doc_id": "wiki:2",
        "evidence": {"old_revision": "2"},
        "proposed_label": "neutral",
        "label_source": "auto_proposed",
    },
]


def test_resume_state_roundtrip(tmp_path: Path) -> None:
    """State autosaves and resumes with the same reviews."""
    state = load_state(tmp_path, "r1")
    state["order"] = order_items(ITEMS, 42)
    state = apply_review(state, "c1", "contradiction", annotator="human-1")
    save_state(tmp_path, "r1", state)
    assert load_state(tmp_path, "r1")["reviews"]["c1"]["label"] == "contradiction"


def test_undo_removes_review() -> None:
    """Undo removes a review entirely."""
    state = apply_review({}, "c1", "neutral", annotator="human-1")
    assert "c1" in state["reviews"]
    assert "c1" not in undo(state, "c1")["reviews"]


def test_blind_mode_never_writes_proposed_label(tmp_path: Path) -> None:
    """Export contains only the human label, never the proposal."""
    state = apply_review({}, "c1", "neutral", annotator="human-1")
    out = tmp_path / "contradiction_gold.yaml"
    n = write_gold(tmp_path, ITEMS, state, out)
    assert n == 1
    text = out.read_text(encoding="utf-8")
    assert "human_verified" in text and "human-1" in text
    assert "auto_proposed" not in text


def test_refuse_llm_annotator() -> None:
    """An LLM id can never be recorded as a human annotator."""
    with pytest.raises(AnnotationError, match="human"):
        apply_review({}, "c1", "neutral", annotator="llm:gpt@1")
    with pytest.raises(AnnotationError, match="label"):
        apply_review({}, "c1", "maybe", annotator="human-1")


def test_refuse_draft_as_gold_output(tmp_path: Path) -> None:
    """Gold writer refuses candidate/draft paths."""
    with pytest.raises(AnnotationError, match="draft"):
        write_gold(tmp_path, ITEMS, {}, tmp_path / "contradictions.draft.yaml")


def test_refuse_unreviewed_item_export(tmp_path: Path) -> None:
    """No item can reach gold without a human id and date."""
    state = {"reviews": {"c1": {"label": "neutral", "date": "2026-01-01"}}}
    with pytest.raises(AnnotationError, match="human id/date"):
        write_gold(tmp_path, ITEMS, state, tmp_path / "contradiction_gold.yaml")


def test_gate_progress_uses_real_counts() -> None:
    """Progress reports real counts and labelled estimate."""
    state = {"reviews": {f"c{i}": {"label": "neutral"} for i in range(12)}}
    p = progress(state, gate=40)
    assert p["verified"] == 12 and p["remaining"] == 28 and not p["gate_met"]
    assert "ESTIMATE" in p["estimate_note"]


def test_kappa_only_from_two_humans() -> None:
    """κ is computed from two human profiles, never one."""
    a = {"reviews": {"c1": {"label": "neutral"}, "c2": {"label": "neutral"}}}
    b = {"reviews": {"c1": {"label": "neutral"}, "c2": {"label": "entailment"}}}
    assert 0.0 <= (kappa_humans(a, b) or 0) <= 1.0
    assert kappa_humans(a, {"reviews": {"c1": {"label": "neutral"}}}) is None
    # Single-category overlap: kappa is undefined (0/0), never a fake 1.0.
    assert kappa_humans(a, a) is None


def test_order_deterministic() -> None:
    """Shuffled review order is reproducible by seed."""
    assert order_items(ITEMS, 42) == order_items(ITEMS, 42)
    assert set(order_items(ITEMS, 42)) == {"c1", "c2"}

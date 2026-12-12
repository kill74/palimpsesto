"""Human annotation CLI for contradiction candidates (DA5).

Pre-loaded from `data/candidates/contradictions.draft.yaml`. Resumable,
autosaving, shuffled (seeded). Blind mode hides the proposed label. Only items
a named human actually reviewed are written to `contradiction_gold.yaml` with
`label_source: human_verified`, annotator id and ISO date. Never fakes a second
annotator or κ.
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import date
from pathlib import Path
from typing import Any

import yaml

GATE = 40
VALID_LABELS = ("contradiction", "entailment", "neutral")


class AnnotationError(ValueError):
    """Raised on invalid annotation state or attempt to fake verification."""


def load_draft(path: Path) -> list[dict[str, Any]]:
    """Load candidate items from the DA2 draft."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    items = data.get("items", [])
    if not items:
        raise AnnotationError(f"no candidates in {path}")
    return items


def order_items(items: list[dict[str, Any]], seed: int = 42) -> list[str]:
    """Deterministic shuffled review order by candidate id."""
    ids = [str(item["id"]) for item in items]
    random.Random(seed).shuffle(ids)
    return ids


def state_path(root: Path, profile: str) -> Path:
    """Path of the resumable annotation state file for a profile."""
    return root / f"data/annotations/state.{profile}.json"


def load_state(root: Path, profile: str) -> dict[str, Any]:
    """Load a state file or return a fresh state."""
    path = state_path(root, profile)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"profile": profile, "reviews": {}, "order": [], "cursor": 0}


def save_state(root: Path, profile: str, state: dict[str, Any]) -> None:
    """Autosave the state atomically (write via temp + replace)."""
    path = state_path(root, profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def apply_review(
    state: dict[str, Any], item_id: str, label: str, *, annotator: str, rationale: str = ""
) -> dict[str, Any]:
    """Record one human review; returns a new state.

    Args:
        state: Current annotation state.
        item_id: Candidate id.
        label: One of `contradiction`, `entailment`, `neutral`.
        annotator: Named human id (never an LLM).
        rationale: Optional human rationale.

    Raises:
        AnnotationError: If label/annotator are invalid or an LLM id is used.
    """
    if label not in VALID_LABELS:
        raise AnnotationError(f"label must be one of {VALID_LABELS}")
    if not annotator or annotator.startswith("llm:") or "@" in annotator and "llm:" in annotator:
        raise AnnotationError("annotator must be a named human id")
    updated = dict(state)
    reviews = dict(state.get("reviews", {}))
    reviews[item_id] = {
        "label": label,
        "annotator": annotator,
        "date": date.today().isoformat(),
        "rationale": rationale,
    }
    updated["reviews"] = reviews
    return updated


def undo(state: dict[str, Any], item_id: str) -> dict[str, Any]:
    """Remove a review (undo)."""
    reviews = dict(state.get("reviews", {}))
    reviews.pop(item_id, None)
    return {**state, "reviews": reviews}


def progress(state: dict[str, Any], *, gate: int = GATE) -> dict[str, Any]:
    """Real counts and an explicitly-labelled time estimate."""
    reviews = state.get("reviews", {})
    n = len(reviews)
    counts = {lab: sum(1 for r in reviews.values() if r["label"] == lab) for lab in VALID_LABELS}
    return {
        "verified": n,
        "gate": gate,
        "remaining": max(0, gate - n),
        "class_balance": counts,
        "gate_met": n >= gate,
        "estimated_minutes_left": round(max(0, gate - n) * 0.5, 1),
        "estimate_note": "ESTIMATE (~30s/item); not a measured result",
    }


def write_gold(root: Path, items: list[dict[str, Any]], state: dict[str, Any], out: Path) -> int:
    """Write only human-reviewed items; refuse to write unverified labels.

    Args:
        root: Repository root.
        items: Draft candidate items.
        state: Annotation state with human reviews.
        out: Output path (must not be a draft path).

    Raises:
        AnnotationError: If output looks like a draft or a review lacks a human.

    Returns:
        Number of human-verified items written.
    """
    del root
    if "draft" in out.name or out.name.startswith("contradictions"):
        raise AnnotationError("refusing to write gold output to a draft/candidate path")
    verified: list[dict[str, Any]] = []
    by_id = {str(i["id"]): i for i in items}
    for item_id, review in state.get("reviews", {}).items():
        item = by_id.get(item_id)
        if item is None:
            raise AnnotationError(f"review {item_id} is not a known candidate")
        if not review.get("annotator") or not review.get("date"):
            raise AnnotationError(f"review {item_id} lacks human id/date")
        verified.append(
            {
                "id": item_id,
                "text_a": item["premise"],
                "text_b": item["hypothesis"],
                "gold_label": review["label"],
                "gold_contradiction": review["label"] == "contradiction",
                "doc_a": item["doc_id"],
                "doc_b": item["doc_id"],
                "evidence": item.get("evidence", {}),
                "label_source": "human_verified",
                "annotator": review["annotator"],
                "date": review["date"],
                "rationale": review.get("rationale", ""),
                "synthetic": False,
            }
        )
    if not verified:
        raise AnnotationError("no human-reviewed items; refusing to write an empty gold file")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "note": "human_verified only; unreviewed items remain in the draft",
                "pairs": verified,
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return len(verified)


def kappa_humans(state_a: dict[str, Any], state_b: dict[str, Any]) -> float | None:
    """Cohen's κ on the overlap of **two human** profiles; None if unavailable.

    None also when κ is mathematically undefined: a single-category
    overlap has expected agreement 1.0 (0/0), which must not be
    reported as perfect agreement (1.0).
    """
    common = set(state_a.get("reviews", {})) & set(state_b.get("reviews", {}))
    if len(common) < 2:
        return None
    labels = VALID_LABELS
    a = [state_a["reviews"][i]["label"] for i in sorted(common)]
    b = [state_b["reviews"][i]["label"] for i in sorted(common)]
    n = len(a)
    observed = sum(1 for x, y in zip(a, b, strict=False) if x == y) / n
    expected = sum((a.count(k) / n) * (b.count(k) / n) for k in labels)
    if expected >= 1.0:
        return None
    return round((observed - expected) / (1 - expected), 4)


def _prompt(item: dict[str, Any], blind: bool, proposed: str) -> None:
    print(f"\nID: {item['id']}  ({item.get('change_type', '?')})")
    print(f"A: {item['premise'][:400]}")
    print(f"B: {item['hypothesis'][:400]}")
    if not blind:
        print(f"Proposed (UNVERIFIED): {proposed}")
    print("Evidence:", json.dumps(item.get("evidence", {}), ensure_ascii=False)[:300])


def run(root: Path, profile: str, annotator: str, *, blind: bool, seed: int = 42) -> dict[str, Any]:
    """Interactive review loop (one keystroke per decision)."""
    items = load_draft(root / "data/candidates/contradictions.draft.yaml")
    state = load_state(root, profile)
    if not state["order"]:
        state["order"] = order_items(items, seed)
    by_id = {str(i["id"]): i for i in items}
    idx = int(state.get("cursor", 0))
    print(
        f"Reviewer: {profile} / {annotator} | blind={blind} | {len(state.get('reviews', {}))} reviewed"
    )
    while idx < len(state["order"]):
        item_id = state["order"][idx]
        item = by_id[item_id]
        if item_id in state.get("reviews", {}):
            idx += 1
            continue
        _prompt(item, blind, str(item.get("proposed_label", "neutral")))
        answer = (
            input("[c]ontradiction / [e]ntailment / [n]eutral / [s]kip / [q]uit: ").strip().lower()
        )
        if answer == "q":
            break
        if answer == "s":
            idx += 1
            continue
        if answer == "u":
            state = undo(state, item_id)
            idx -= 1
            continue
        label = {"c": "contradiction", "e": "entailment", "n": "neutral"}.get(answer)
        if label is None:
            print("invalid key; try again")
            continue
        rationale = input("rationale (optional): ").strip()
        state = apply_review(state, item_id, label, annotator=annotator, rationale=rationale)
        idx += 1
        state["cursor"] = idx
        save_state(root, profile, state)
    state["cursor"] = idx
    save_state(root, profile, state)
    return progress(state)


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--profile", default="reviewer1")
    parser.add_argument("--annotator", required=True, help="Named human id (never llm:*)")
    parser.add_argument("--blind", action="store_true", help="Hide the proposed label")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--export", action="store_true", help="Export reviewed items to contradiction_gold.yaml"
    )
    args = parser.parse_args()
    root = Path(args.root).resolve()
    state = load_state(root, args.profile)
    if args.export:
        items = load_draft(root / "data/candidates/contradictions.draft.yaml")
        n = write_gold(root, items, state, root / "benchmark/data/contradiction_gold.yaml")
        print(f"exported {n} human_verified items to benchmark/data/contradiction_gold.yaml")
    else:
        print(
            json.dumps(
                run(root, args.profile, args.annotator, blind=args.blind, seed=args.seed),
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    main()

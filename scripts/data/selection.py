"""Seeded deterministic document selection for the benchmark corpus (DA1)."""

from __future__ import annotations

import random
from typing import Any


def select_documents(candidates: list[dict[str, Any]], n: int, seed: int) -> list[dict[str, Any]]:
    """Select `n` documents deterministically from `candidates`.

    Preference is given to documents with more amendments (more version pairs),
    then the result is shuffled with a seeded RNG and truncated. Same seed +
    same candidates always produce the same list.

    Args:
        candidates: Dictionaries with at least `id` and `amendments`.
        n: Maximum number of documents to select.
        seed: RNG seed (recorded in the datasheet).

    Returns:
        A new list of selected candidate dictionaries.
    """
    ordered = sorted(
        candidates,
        key=lambda d: (
            -int(d.get("priority", 0)),
            -int(d.get("amendments", 0)),
            str(d.get("id", d.get("doc_id", ""))),
        ),
    )
    rng = random.Random(seed)
    rng.shuffle(ordered)
    selected = ordered[: max(0, n)]
    return [dict(d) for d in selected]

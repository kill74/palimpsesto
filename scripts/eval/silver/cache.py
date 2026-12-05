"""Content-addressed annotation cache + call budget (LS1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def cache_key(
    model_digest: str,
    prompt_text_hash: str,
    guidelines_version: str,
    temperature: float,
    seed: int,
    sample_index: int,
    item_hash: str,
) -> str:
    """Full cache key per LS1: model digest, prompt hash, guidelines, params, item."""
    return "|".join(
        [
            model_digest,
            prompt_text_hash,
            guidelines_version,
            str(temperature),
            str(seed),
            str(sample_index),
            item_hash,
        ]
    )


def hash_text(text: str) -> str:
    """SHA-256 of a string."""
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Cache:
    """On-disk content-addressed cache; every raw response stored with a hash."""

    def __init__(self, root: Path) -> None:
        """Configure cache directory."""
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.hits = 0
        self.misses = 0

    def _path(self, key: str) -> Path:
        safe = hash_text(key)[:32]
        return self.root / f"{safe}.json"

    def get(self, key: str) -> Any | None:
        """Return cached value or None; counts hit/miss."""
        path = self._path(key)
        if path.exists():
            self.hits += 1
            return json.loads(path.read_text(encoding="utf-8"))
        self.misses += 1
        return None

    def put(self, key: str, value: Any) -> None:
        """Store a value; attach a hash of the canonical JSON."""
        canonical = json.dumps(value, ensure_ascii=False, sort_keys=True)
        self._path(key).write_text(
            json.dumps({"value": value, "sha256": hash_text(canonical)}, ensure_ascii=False),
            encoding="utf-8",
        )


class CallBudget:
    """Hard call budget; never exceeded."""

    def __init__(self, max_calls: int) -> None:
        """Set the maximum number of LLM calls allowed."""
        self.max_calls = max_calls
        self.used = 0

    def allow(self) -> bool:
        """Return True if a call is within budget; does not consume."""
        return self.used < self.max_calls

    def consume(self) -> None:
        """Consume one call; raise if over budget (never exceeded)."""
        if self.used >= self.max_calls:
            raise RuntimeError(f"call budget exceeded: {self.used}/{self.max_calls}")
        self.used += 1

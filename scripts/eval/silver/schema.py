"""Provenance-tier schema validator (LS8 honesty).

Fails on tier forgery: `llm_silver`/`needs_human`/`auto_proposed` can never
carry a human annotator id; `human_verified` requires a real annotator id and
date and rejects any `llm:*` id; `llm_silver` requires >=2 annotator
configurations. Annotator ids for LLMs are `llm:<model>@<version>:<prompt_id>`.
"""

from __future__ import annotations

from typing import Any

LABEL_SOURCES = (
    "human_verified",
    "llm_silver",
    "constructed",
    "external_human_dataset",
    "needs_human",
    "auto_proposed",
    "SYNTHETIC-CONTROL",
)
VALID_LABELS = ("contradiction", "entailment", "neutral", "unclear")
LLM_TIERS = ("llm_silver", "needs_human", "auto_proposed")
LLM_PREFIX = "llm:"


class SchemaError(ValueError):
    """Raised on a provenance or schema violation."""


def _is_llm(annotator: str) -> bool:
    return annotator.startswith(LLM_PREFIX)


def validate_annotation(item: dict[str, Any]) -> None:
    """Validate one annotated item; raise `SchemaError` on any violation.

    Args:
        item: Mapping with at least `id`, `label`, `label_source`.
    """
    if not item.get("id"):
        raise SchemaError("missing id")
    if item.get("label") not in VALID_LABELS and item.get("label") is not None:
        raise SchemaError(f"invalid label: {item.get('label')!r}")
    source = item.get("label_source")
    if source not in LABEL_SOURCES:
        raise SchemaError(f"invalid label_source: {source!r}")

    annotator = item.get("annotator")
    annotators: list[str] = []
    if isinstance(annotator, list):
        annotators = [str(a) for a in annotator]
    elif annotator is not None:
        annotators = [str(annotator)]

    if source == "human_verified":
        if not annotators or any(_is_llm(a) for a in annotators):
            raise SchemaError("human_verified requires a real human id and rejects llm:* ids")
        if any(a.lower().startswith("llm") for a in annotators):
            raise SchemaError("human_verified annotator must not be an llm id")
        if not item.get("date"):
            raise SchemaError("human_verified requires an annotation date")
        return

    if source in LLM_TIERS:
        if any(not _is_llm(a) for a in annotators):
            raise SchemaError(f"{source}: annotator ids must be llm:* (no human id allowed)")
        for a in annotators:
            if "@" not in a:
                raise SchemaError(
                    f"llm annotator id must include version (llm:<model>@<version>): {a!r}"
                )

    if source == "llm_silver":
        if len(set(annotators)) < 2:
            raise SchemaError("llm_silver requires >=2 distinct annotator configurations")
        if item.get("label") not in ("contradiction", "entailment", "neutral"):
            raise SchemaError("llm_silver requires a concrete label (not unclear/None)")


def validate_dataset(dataset: dict[str, Any]) -> None:
    """Validate a whole silver/gold dataset document."""
    items = dataset.get("items", dataset.get("pairs", []))
    for i, item in enumerate(items):
        try:
            validate_annotation(item)
        except SchemaError as exc:
            raise SchemaError(f"items[{i}]: {exc}") from exc

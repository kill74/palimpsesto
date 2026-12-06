"""Pre-committed silver policy (LS2/LS3) — fixed before any real run.

The control-accuracy threshold is set here and committed BEFORE running real
annotation. It is NEVER changed or re-tuned after seeing results.
"""

from __future__ import annotations

# Strict aggregation is the default; majority is sensitivity-only.
DEFAULT_POLICY = "strict"
# Control gate (set before the first real run; do not edit to make a run pass).
CONTROL_ACCURACY_THRESHOLD = 0.75  # per-annotator accuracy on known-truth controls
MIN_CONTROLS = 5
# Self-consistency samples per annotator configuration.
SAMPLES_PER_CONFIG = 3
# Injected control rate in batches.
CONTROL_RATE = 0.15
# Annotator temperature (>0 for self-consistency) and seed.
TEMPERATURE = 0.2
SEED = 42
# Pilot vs real run.
PILOT_N = 8
REAL_MIN_POOL = 120
# These annotator models are smoke/pilot only; not allowed for the real run.
SMOKE_ONLY_MODELS = ("qwen2.5:0.5b",)


def check_circularity(
    annotator_models: list[str], nli_model_under_test: str, nli_backend_models: list[str]
) -> None:
    """Fail if an annotator is (or equals) the NLI model under test.

    Args:
        annotator_models: Annotator model ids (`model@digest` or model name).
        nli_model_under_test: `settings.nli_model`.
        nli_backend_models: Any extra NLI backend model ids (e.g. Ollama NLI).

    Raises:
        ValueError: On overlap (circularity guard, §2.2).
    """
    under = {nli_model_under_test.strip().lower(), *(m.strip().lower() for m in nli_backend_models)}
    under.discard("")
    for model in annotator_models:
        name = model.split("@")[0].strip().lower()
        full = model.strip().lower()
        if name in under or full in under or any(u and u in full for u in under):
            raise ValueError(f"circularity: annotator {model!r} is the NLI model under test")


def control_gate(per_annotator_accuracy: dict[str, float]) -> bool:
    """Return True if every annotator meets the pre-committed control threshold."""
    return bool(per_annotator_accuracy) and all(
        acc >= CONTROL_ACCURACY_THRESHOLD for acc in per_annotator_accuracy.values()
    )

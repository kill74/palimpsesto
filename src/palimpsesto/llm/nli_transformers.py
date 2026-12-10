"""Dedicated multilingual NLI backend via HuggingFace transformers.

Implements `NLIClassifier` with a local XNLI sequence-classification model
(default `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`, multilingual and
PT-PT capable), running on CPU by default (`device="cpu"`).

Design decisions and invariants:

- Heavy dependencies are OPTIONAL (`pip install .[nli]`): `transformers`
  and `torch` are imported lazily inside the load/classify helpers, so
  importing this module never requires them.
- Lazy, single-flight load: tokenizer + model are loaded on first use
  under a per-instance lock with double-checked `_available` (see
  `_ensure_loaded`). Inference runs in worker threads (`asyncio.to_thread`)
  on a process-shared instance supplied by the factory cache in
  `palimpsesto.llm.nli`, so concurrent cold-start predicts must not race
  the one-time assignment.
- Failure discipline matches the Ollama backend: a missing extra, missing
  model, or any load/classify error yields `nli_status="unavailable"`
  (placeholder `neutral`, score 0.0, warning logged) — never a silent
  real neutral — and `predict` does not raise for backend reasons.
  `_available` is tri-state (`None` = not attempted yet) and is cached
  *per instance*; the factory evicts failed instances so a later caller
  retries with a fresh classifier.
- Long inputs are sentence-split and aggregated exactly like the Ollama
  backend (`split_sentences` + `aggregate_labels`); each individual model
  call additionally truncates tokens at 512 (`max_length=512`).
- No network beyond the HuggingFace cache (and none at all with
  `local_files_only=True`); no other services are contacted.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any, cast

from palimpsesto.llm.nli import (
    DEFAULT_FALLBACK_LABEL,
    DEFAULT_MAX_INPUT_CHARS,
    OK,
    UNAVAILABLE,
    NLIResult,
    aggregate_labels,
    split_sentences,
)

logger = logging.getLogger(__name__)

DEFAULT_NLI_MODEL = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"

# Substring keys matched (case-insensitively) against XNLI-style model
# config labels by `_canon_label`; see its docstring for precedence.
_ENTAIL_KEYS = ("entailment", "entail", "ENTAILMENT")
_CONTRA_KEYS = ("contradiction", "contradict", "CONTRADICTION")
_NEUTRAL_KEYS = ("neutral", "NEUTRAL")


@dataclass
class TransformersNLIClassifier:
    """`NLIClassifier` backed by a local transformers XNLI model on CPU.

    Attributes:
        model: HF model id (or local path) for tokenizer + classifier;
            also the `model` name reported to callers/factory cache.
        device: Torch device string (`"cpu"` default) the model and
            inputs are moved to.
        max_input_chars: Per-side character budget before sentence
            splitting/aggregation (same policy as the Ollama backend).
        local_files_only: Passed to `from_pretrained`; `True` forbids any
            HuggingFace hub download (offline operation from cache).
        revision: HF revision/branch passed to `from_pretrained`.
        _model: Loaded `AutoModelForSequenceClassification`, or `None`
            before a successful load.
        _tokenizer: Loaded `AutoTokenizer`, or `None` before load.
        _load_failed: Reserved load-failure flag (currently unused; load
            outcome is tracked by `_available`).
        _available: Tri-state load outcome — `None` not attempted,
            `True` loaded, `False` failed (cached per instance; see the
            factory eviction rule in `palimpsesto.llm.nli`).
        _load_lock: Guards the one-time lazy load (single-flight under
            concurrent `to_thread` workers).
    """

    model: str = DEFAULT_NLI_MODEL
    device: str = "cpu"
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    local_files_only: bool = False
    revision: str = "main"
    _model: Any = field(default=None, init=False, repr=False)
    _tokenizer: Any = field(default=None, init=False, repr=False)
    _load_failed: bool = field(default=False, init=False, repr=False)
    _available: bool | None = field(default=None, init=False, repr=False)
    # Inference runs in worker threads on a process-shared instance, so the
    # lazy load must be single-flight (double-checked locking): concurrent
    # cold-start predicts would otherwise race _model/_available assignment.
    _load_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def _ensure_loaded(self) -> bool:
        """Return whether the model is loaded, loading it once if needed.

        Double-checked locking: the unlocked fast path serves every call
        after the first, while concurrent cold-start callers (predict runs
        in worker threads) queue on `_load_lock` and re-check before the
        single `_load_once` load — so tokenizer/model assignment happens
        exactly once per instance.

        Returns:
            `True` if loaded; `False` if a previous load attempt failed
            (cached per instance) or the load attempted now fails.
        """
        if self._available is not None:
            return self._available
        with self._load_lock:
            if self._available is not None:
                return self._available
            return self._load_once()

    def _load_once(self) -> bool:
        """Load tokenizer+model and set `_available` (caller holds the lock).

        Any failure — `transformers`/`torch` missing (optional `[nli]`
        extra not installed), model unavailable, or offline cache miss —
        is logged as a warning and recorded as `_available=False`; it is
        never propagated, because callers report it in-band as
        `unavailable`. A failure after `from_pretrained` (e.g. seeding)
        likewise marks the instance unavailable even though weights may
        be resident.

        Returns:
            The new `_available` value.
        """
        try:
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(
                self.model, revision=self.revision, local_files_only=self.local_files_only
            )
            self._model = AutoModelForSequenceClassification.from_pretrained(
                self.model, revision=self.revision, local_files_only=self.local_files_only
            )
            self._model.to(self.device)
            self._model.eval()  # eval mode: no dropout; argmax classification
            import torch as _torch

            # fixed seed; inference is deterministic. `from_pretrained` above
            # already required torch; any failure here is caught by the outer
            # `except ... logger.warning; _available=False` — never suppressed.
            _torch.manual_seed(0)
            self._available = True
        except Exception as e:  # noqa: BLE001 - missing extra / no model / no net
            logger.warning("Transformers NLI unavailable (%s): %s", self.model, e)
            self._available = False
        return self._available

    def _id2label(self) -> dict[int, str]:
        """Map model class id -> label from the loaded model config.

        Returns:
            `{int(class_id): label}` built from `model.config.id2label`;
            `{}` when no model/config is present (callers then fall back
            to positional string labels that `_canon_label` will mostly
            reject).
        """
        cfg = getattr(self._model, "config", None)
        id2label = getattr(cfg, "id2label", None) or {}
        return {int(k): str(v) for k, v in id2label.items()}

    def _classify_pair(self, premise: str, hypothesis: str) -> NLIResult:
        """Classify one unsplit pair with the loaded model; never raises.

        Tokenizes the pair (truncated at 512 tokens, padded), moves inputs
        to `self.device`, and softmax-scores classes under `torch.no_grad`.
        Each probability is bucketed by canonicalising its config label
        (`_canon_label`); if a model used several ids for one canonical
        label, the max probability per label wins. The winning label's
        probability becomes `score`, and `raw_label` preserves the config
        label of the argmax class. A model whose labels canonicalise to
        nothing matches no canonical class and returns `unavailable`
        (never a fabricated entailment at 0.0).

        Args:
            premise: Supporting text for this chunk pair.
            hypothesis: Claim for this chunk pair.

        Returns:
            `ok` result on success; `unavailable` (placeholder `neutral`,
            score 0.0, warning logged) when not loaded or on any error.
        """
        if not self._ensure_loaded():
            return NLIResult(label=DEFAULT_FALLBACK_LABEL, score=0.0, nli_status=UNAVAILABLE)
        try:
            import torch

            inputs = self._tokenizer(
                premise,
                hypothesis,
                return_tensors="pt",
                truncation=True,
                max_length=512,
                padding=True,
            )
            inputs = {k: v.to(self.device) for k, v in inputs.items()}
            with torch.no_grad():
                logits = self._model(**inputs).logits[0]
                probs = torch.softmax(logits.float(), dim=-1).tolist()

            id2label = self._id2label()
            scores: dict[str, float] = {"entailment": 0.0, "contradiction": 0.0, "neutral": 0.0}
            matched = False
            for idx, prob in enumerate(probs):
                raw = id2label.get(idx, str(idx)).lower()
                canon = _canon_label(raw)
                if canon is not None:
                    matched = True
                    scores[canon] = max(scores[canon], float(prob))
            if not matched:
                # Model labels none of the canonical classes (config drift):
                # reporting entailment@0.0 as "ok" would fabricate a verdict.
                logger.warning(
                    "Transformers NLI labels %s match no canonical class; unavailable",
                    id2label,
                )
                return NLIResult(label=DEFAULT_FALLBACK_LABEL, score=0.0, nli_status=UNAVAILABLE)

            best = max(scores, key=lambda k: scores[k])
            return NLIResult(
                label=cast(Any, best),
                score=scores[best],
                raw_label=id2label.get(probs.index(max(probs)), None),
                nli_status=OK,
            )
        except Exception as e:  # noqa: BLE001 - fail visible
            logger.warning("Transformers NLI classify error (not neutral): %s", e)
            return NLIResult(label=DEFAULT_FALLBACK_LABEL, score=0.0, nli_status=UNAVAILABLE)

    def _predict_sync(self, premise: str, hypothesis: str) -> NLIResult:
        """Synchronous predict body (split, classify chunks, aggregate).

        Args:
            premise: Supporting text (split by `_build_pairs`).
            hypothesis: Claim (split by `_build_pairs`).

        Returns:
            Aggregated result per `aggregate_labels` (any unavailable
            chunk poisons the aggregate to `unavailable`).
        """
        pairs = _build_pairs(premise, hypothesis, self.max_input_chars)
        results = [self._classify_pair(p, h) for p, h in pairs]
        return aggregate_labels(results)

    async def predict(self, premise: str, hypothesis: str) -> NLIResult:
        """Classify one pair off the event loop; never raises for backend errors.

        Inference is synchronous CPU work (tokenizer + torch); running it
        inline would block the event loop for every pair, so the whole
        `_predict_sync` body executes via `asyncio.to_thread`.

        Args:
            premise: Supporting text.
            hypothesis: Claim to check.

        Returns:
            Aggregated result; backend failure yields
            `nli_status="unavailable"`. Caller cancellation may still
            propagate as `asyncio.CancelledError`.
        """
        import asyncio

        return await asyncio.to_thread(self._predict_sync, premise, hypothesis)

    async def predict_batch(self, pairs: list[tuple[str, str]]) -> list[NLIResult]:
        """Predict for many pairs sequentially (one `to_thread` at a time).

        Unlike the Ollama backend there is no semaphore/gather fan-out:
        each pair is awaited in turn — simple, memory-flat, and safe
        against oversubscribing CPU threads — at the cost of throughput
        on large scans.

        Args:
            pairs: `(premise, hypothesis)` pairs in caller order.

        Returns:
            One result per pair, same order.
        """
        return [await self.predict(p, h) for p, h in pairs]


def _canon_label(raw: str) -> str | None:
    """Canonicalise a model label string by substring match.

    Matching is case-insensitive (`raw` and the candidate keys are both
    lowercased, so the uppercase entries in `_ENTAIL_KEYS` etc. are
    redundant but harmless) and substring-based, so labels like
    `LABEL_0`-style names only match if they literally contain a key.
    Precedence is entailment, then contradiction, then neutral — a label
    containing several keys resolves to the earliest in that order.

    Args:
        raw: Label string from the model config.

    Returns:
        `"entailment"`/`"contradiction"`/`"neutral"`, or `None` when no
        key matches (the id is then ignored by `_classify_pair`).
    """
    r = raw.lower().strip()
    if any(k.lower() in r for k in _ENTAIL_KEYS):
        return "entailment"
    if any(k.lower() in r for k in _CONTRA_KEYS):
        return "contradiction"
    if any(k.lower() in r for k in _NEUTRAL_KEYS):
        return "neutral"
    return None


def _build_pairs(premise: str, hypothesis: str, max_chars: int) -> list[tuple[str, str]]:
    """Split overlong sides into chunk pairs (same policy as OllamaNLI).

    Keep in sync with `OllamaNLIClassifier._build_pairs`: a lone overlong
    side is broadcast against the intact other side; when both sides are
    overlong, chunks are aligned positionally after padding the shorter
    side with `""`. Empty sides degrade to a single `""` chunk.

    Args:
        premise: Supporting text.
        hypothesis: Claim to check.
        max_chars: Per-side character budget before splitting.

    Returns:
        The chunk pairs to classify and aggregate.
    """
    p_chunks = split_sentences(premise, max_chars) or [""]
    h_chunks = split_sentences(hypothesis, max_chars) or [""]
    if len(p_chunks) > 1 and len(h_chunks) == 1:
        return [(p, h_chunks[0]) for p in p_chunks]
    if len(h_chunks) > 1 and len(p_chunks) == 1:
        return [(p_chunks[0], h) for h in h_chunks]
    if len(p_chunks) > 1 and len(h_chunks) > 1:
        n = max(len(p_chunks), len(h_chunks))
        p_chunks += [""] * (n - len(p_chunks))
        h_chunks += [""] * (n - len(h_chunks))
        return list(zip(p_chunks, h_chunks, strict=False))
    return [(p_chunks[0], h_chunks[0])]


__all__ = ["DEFAULT_NLI_MODEL", "TransformersNLIClassifier"]

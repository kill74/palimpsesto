"""Dedicated multilingual NLI backend via HuggingFace transformers.

Implements `NLIClassifier`. Model default `mDeBERTa-v3-base-xnli-multilingual`
(multilingual XNLI, PT-PT capable). CPU by default. Heavy deps are OPTIONAL:
`pip install .[nli]`. Imports are lazy; if `transformers`/`torch` or the model
are unavailable, `predict` returns `nli_status="unavailable"` (never silent
neutral). No network beyond HuggingFace model cache + no other services.
"""

from __future__ import annotations

import logging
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

# Candidate label keys used by XNLI-style models.
_ENTAIL_KEYS = ("entailment", "entail", "ENTAILMENT")
_CONTRA_KEYS = ("contradiction", "contradict", "CONTRADICTION")
_NEUTRAL_KEYS = ("neutral", "NEUTRAL")


@dataclass
class TransformersNLIClassifier:
    """`NLIClassifier` backed by a local transformers XNLI model on CPU."""

    model: str = DEFAULT_NLI_MODEL
    device: str = "cpu"
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    local_files_only: bool = False
    revision: str = "main"
    _model: Any = field(default=None, init=False, repr=False)
    _tokenizer: Any = field(default=None, init=False, repr=False)
    _load_failed: bool = field(default=False, init=False, repr=False)
    _available: bool | None = field(default=None, init=False, repr=False)

    def _ensure_loaded(self) -> bool:
        """Lazily load tokenizer+model once. False if unavailable."""
        if self._available is not None:
            return self._available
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
        """Map model id -> label from the loaded model config."""
        cfg = getattr(self._model, "config", None)
        id2label = getattr(cfg, "id2label", None) or {}
        return {int(k): str(v) for k, v in id2label.items()}

    def _classify_pair(self, premise: str, hypothesis: str) -> NLIResult:
        """NLI for one pair via the loaded transformers model; never raises."""
        """Single pair classification; `unavailable` if backend can't answer."""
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
            for idx, prob in enumerate(probs):
                raw = id2label.get(idx, str(idx)).lower()
                canon = _canon_label(raw)
                if canon is not None:
                    scores[canon] = max(scores[canon], float(prob))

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

    async def predict(self, premise: str, hypothesis: str) -> NLIResult:
        """NLI for premise/hypothesis; never raises (nli_status=unavailable)."""
        pairs = _build_pairs(premise, hypothesis, self.max_input_chars)
        results = [self._classify_pair(p, h) for p, h in pairs]
        return aggregate_labels(results)

    async def predict_batch(self, pairs: list[tuple[str, str]]) -> list[NLIResult]:
        """Predict for many pairs."""
        return [await self.predict(p, h) for p, h in pairs]


def _canon_label(raw: str) -> str | None:
    """Canonicalize a model label string to entailment/neutral/contradiction."""
    r = raw.lower().strip()
    if any(k.lower() in r for k in _ENTAIL_KEYS):
        return "entailment"
    if any(k.lower() in r for k in _CONTRA_KEYS):
        return "contradiction"
    if any(k.lower() in r for k in _NEUTRAL_KEYS):
        return "neutral"
    return None


def _build_pairs(premise: str, hypothesis: str, max_chars: int) -> list[tuple[str, str]]:
    """Split overlong sides into sentences (same policy as OllamaNLI)."""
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

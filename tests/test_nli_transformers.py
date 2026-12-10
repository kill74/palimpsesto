"""Tests for the transformers NLI backend without downloading models."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from palimpsesto.llm.nli_transformers import (
    TransformersNLIClassifier,
    _build_pairs,
    _canon_label,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ENTAILMENT", "entailment"),
        ("entail", "entailment"),
        ("contradiction", "contradiction"),
        ("CONTRADICT", "contradiction"),
        ("neutral", "neutral"),
        ("NEUTRAL", "neutral"),
        ("other", None),
    ],
)
def test_canon_label_mapping(raw: str, expected: str | None) -> None:
    """Label aliases map deterministically (critical: never swap classes)."""
    assert _canon_label(raw) == expected


def test_build_pairs_splitting() -> None:
    """Overlong sides split into sentences; short input stays one pair."""
    assert _build_pairs("curto", "curto", 1000) == [("curto", "curto")]
    long_premise = "Frase um. " * 40
    pairs = _build_pairs(long_premise, "hipótese", 50)
    assert len(pairs) > 1
    assert all(h == "hipótese" for _, h in pairs)


@pytest.mark.asyncio
async def test_unavailable_when_model_cannot_load() -> None:
    """A bogus model with local_files_only=True yields `unavailable`, not neutral."""
    clf = TransformersNLIClassifier(model="nonexistent/model-xyz", local_files_only=True)
    result = await clf.predict("a", "b")
    assert result.nli_status == "unavailable"
    assert result.label == "neutral"  # conservative label, status is explicit


class _Tensor:
    def __init__(self, data: object) -> None:
        self.data = data

    def to(self, _device: str) -> _Tensor:
        return self

    def float(self) -> _Tensor:
        return self

    def tolist(self) -> object:
        return self.data

    def __getitem__(self, index: int) -> _Tensor:
        data = self.data
        assert isinstance(data, list)
        return _Tensor(data[index])


class _FakeTorch(SimpleNamespace):
    @staticmethod
    def softmax(logits: _Tensor, dim: int) -> _Tensor:
        del dim
        return _Tensor(logits.data)

    @staticmethod
    def manual_seed(_value: int) -> None:
        return None

    class no_grad:  # noqa: N801 - mirrors torch API
        def __enter__(self) -> None:
            return None

        def __exit__(self, *_exc: object) -> bool:
            return False


class _Tokenizer:
    def __call__(self, *_args: object, **_kwargs: object) -> dict[str, _Tensor]:
        return {"input_ids": _Tensor([1, 2])}


class _Model:
    config = SimpleNamespace(id2label={0: "entailment", 1: "neutral", 2: "contradiction"})

    def to(self, _device: str) -> _Model:
        return self

    def eval(self) -> _Model:
        return self

    def __call__(self, **_inputs: object) -> SimpleNamespace:
        # highest probability on index 2 = contradiction
        return SimpleNamespace(logits=[_Tensor([0.1, 0.2, 0.7])])


class _ModelUnknownLabels:
    config = SimpleNamespace(id2label={0: "label_a", 1: "label_b", 2: "label_c"})

    def to(self, _device: str) -> _ModelUnknownLabels:
        return self

    def eval(self) -> _ModelUnknownLabels:
        return self

    def __call__(self, **_inputs: object) -> SimpleNamespace:
        return SimpleNamespace(logits=[_Tensor([0.1, 0.2, 0.7])])


def test_classify_pair_unknown_labels_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No canonical label match must be `unavailable`, never entailment@0.0 ok."""
    monkeypatch.setitem(sys.modules, "torch", _FakeTorch())
    clf = TransformersNLIClassifier()
    clf._available = True
    clf._tokenizer = _Tokenizer()
    clf._model = _ModelUnknownLabels()
    result = clf._classify_pair("premissa", "hipótese")
    assert result.nli_status == "unavailable"
    assert result.score == 0.0


def test_classify_pair_maps_argmax(monkeypatch: pytest.MonkeyPatch) -> None:
    """The argmax probability is mapped through id2label to the canonical label."""
    monkeypatch.setitem(sys.modules, "torch", _FakeTorch())
    clf = TransformersNLIClassifier()
    clf._available = True
    clf._tokenizer = _Tokenizer()
    clf._model = _Model()
    result = clf._classify_pair("premissa", "hipótese")
    assert result.nli_status == "ok"
    assert result.label == "contradiction"
    assert result.score == pytest.approx(0.7)

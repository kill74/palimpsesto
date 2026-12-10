"""Unit tests for the Ollama NLI backend and JSON parsing (no network)."""

from __future__ import annotations

import pytest

from palimpsesto.llm.client import LLMError, LLMResponse
from palimpsesto.llm.nli import OllamaNLIClassifier, _parse_nli_json


class _FakeClient:
    model = "m"

    def __init__(
        self, text: str = '{"label": "contradiction", "score": 0.9}', fail: bool = False
    ) -> None:
        self.text = text
        self.fail = fail
        self.calls = 0

    async def generate(self, **kwargs: object) -> LLMResponse:
        self.calls += 1
        if self.fail:
            raise LLMError("boom")
        return LLMResponse(text=self.text, model="m")


@pytest.mark.asyncio
async def test_predict_caches_and_batches() -> None:
    client = _FakeClient()
    clf = OllamaNLIClassifier(client=client)  # type: ignore[arg-type]
    first = await clf.predict("a", "b")
    second = await clf.predict("a", "b")
    assert first.label == "contradiction" and second.label == "contradiction"
    assert client.calls == 1  # cached
    batch = await clf.predict_batch([("a", "b"), ("c", "d")])
    assert len(batch) == 2


@pytest.mark.asyncio
async def test_classify_pair_llm_error_is_unavailable() -> None:
    clf = OllamaNLIClassifier(client=_FakeClient(fail=True))  # type: ignore[arg-type]
    result = await clf.predict("a", "b")
    assert result.nli_status == "unavailable"


def test_build_pairs_splits_long_side() -> None:
    clf = OllamaNLIClassifier(client=_FakeClient(), max_input_chars=50)  # type: ignore[arg-type]
    pairs = clf._build_pairs("Frase um. " * 40, "curto")
    assert len(pairs) > 1
    assert all(h == "curto" for _, h in pairs)


@pytest.mark.parametrize(
    ("raw", "expected_label", "expected_status"),
    [
        ('{"label": "entailment", "score": 0.8}', "entailment", "ok"),
        ('{"prediction": "neutral"}', "neutral", "ok"),
        (
            '{"class": "contradiction", "confidence": "x"}',
            "contradiction",
            "ok",
        ),  # bad score -> 0.5
        ('{"no_label": 1}', "neutral", "unavailable"),
        ("not json at all", "neutral", "unavailable"),
        ('```json\n{"label": "entailment"}\n```', "entailment", "ok"),
    ],
)
def test_parse_nli_json(raw: str, expected_label: str, expected_status: str) -> None:
    result = _parse_nli_json(raw)
    assert result.label == expected_label
    assert result.nli_status == expected_status

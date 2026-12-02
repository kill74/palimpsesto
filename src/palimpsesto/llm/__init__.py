"""LLM package."""

from palimpsesto.llm.client import LLMError, LLMResponse, OllamaClient
from palimpsesto.llm.nli import (
    FakeNLI,
    NLIClassifier,
    NLIError,
    NLILabel,
    NLIResult,
    OllamaNLIClassifier,
    build_nli_classifier,
)

__all__ = [
    "FakeNLI",
    "LLMError",
    "LLMResponse",
    "NLIClassifier",
    "NLIError",
    "NLILabel",
    "NLIResult",
    "OllamaClient",
    "OllamaNLIClassifier",
    "build_nli_classifier",
]

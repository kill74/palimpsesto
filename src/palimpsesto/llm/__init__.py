"""LLM and NLI entry points.

Re-exports the Ollama client (`OllamaClient`, `LLMResponse`, `LLMError`) and
the NLI abstraction (`NLIClassifier`, `NLIResult`, `NLILabel`,
`OllamaNLIClassifier`, `FakeNLI`, `build_nli_classifier`).

The transformers-backed classifier is intentionally not re-exported here:
its heavy optional dependencies are imported lazily by
`palimpsesto.llm.nli_transformers`, so importing this package stays cheap and
works without the `[nli]` extra installed. Use `build_nli_classifier` to get
one through the process-wide factory cache.
"""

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

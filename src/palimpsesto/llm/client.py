"""LLM client for Ollama integration."""

from __future__ import annotations

import asyncio
import logging
import random
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from palimpsesto.config import settings

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


@dataclass
class _Breaker:
    """Per-endpoint circuit state: closed -> open -> half-open."""

    failures: int = 0
    opened_at: float | None = None
    half_open: bool = False


_BREAKERS: dict[str, _Breaker] = {}
_BREAKER_LOCK = threading.Lock()


def reset_circuit_breakers() -> None:
    """Clear all breaker state (tests/ops)."""
    with _BREAKER_LOCK:
        _BREAKERS.clear()


def _breaker_allow(url: str) -> None:
    """Allow a request or raise `CircuitOpenError` (single half-open trial).

    Args:
        url: Request URL (breaker key is its origin).

    Raises:
        CircuitOpenError: If the circuit is open and the cooldown has not elapsed,
            or a half-open trial is already in flight.
    """
    key = url.split("/api/")[0]
    with _BREAKER_LOCK:
        state = _BREAKERS.setdefault(key, _Breaker())
        if state.opened_at is None:
            return
        if not state.half_open and time.monotonic() - state.opened_at >= settings.ollama_circuit_reset_seconds:
            state.half_open = True  # this caller becomes the trial
            return
        raise CircuitOpenError(f"circuit open for {key}; failing fast")


def _breaker_record(url: str, *, success: bool) -> None:
    """Record the outcome of a request (closes on success, re-opens on failure)."""
    key = url.split("/api/")[0]
    with _BREAKER_LOCK:
        state = _BREAKERS.setdefault(key, _Breaker())
        if success:
            state.failures = 0
            state.opened_at = None
            state.half_open = False
            return
        state.failures += 1
        if state.half_open or state.failures >= settings.ollama_circuit_failure_threshold:
            state.opened_at = time.monotonic()
            state.half_open = False


async def _post_with_retries(
    client: httpx.AsyncClient,
    url: str,
    *,
    json: dict[str, Any],
    timeout: float,
    max_retries: int | None = None,
    backoff: float | None = None,
) -> httpx.Response:
    """Send a request, retrying transient failures with jitter.

    Retries on transport errors and HTTP 429/500/502/503/504, honouring a
    numeric `Retry-After` (capped at 30 s). Non-retryable statuses raise
    immediately via `raise_for_status`.

    Args:
        client: Async HTTP client.
        url: Absolute URL.
        json: Request body.
        timeout: Per-attempt timeout in seconds.
        max_retries: Overrides `settings.ollama_max_retries`.
        backoff: Overrides `settings.ollama_retry_backoff`.

    Returns:
        The successful response.

    Raises:
        LLMError: On a non-retryable HTTP status or when retries are exhausted.
    """
    _breaker_allow(url)
    retries = settings.ollama_max_retries if max_retries is None else max_retries
    base = settings.ollama_retry_backoff if backoff is None else backoff
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        delay = base * (2**attempt)
        if delay:
            delay += random.uniform(0, delay * 0.1)  # jitter
        try:
            response = await client.post(url, json=json, timeout=timeout)
        except httpx.TransportError as exc:
            last_exc = exc
        else:
            if response.status_code not in _RETRYABLE_STATUS:
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise LLMError(f"Ollama HTTP error: {exc}") from exc
                _breaker_record(url, success=True)
                return response
            last_exc = httpx.HTTPStatusError(
                f"HTTP {response.status_code}", request=response.request, response=response
            )
            retry_after = response.headers.get("Retry-After", "")
            if isinstance(retry_after, str) and retry_after.strip().isdigit():
                delay = float(min(int(retry_after), 30))
        if attempt < retries:
            await asyncio.sleep(delay)
    _breaker_record(url, success=False)
    if last_exc is None:
        raise LLMError("Ollama request failed with no recorded error")
    raise LLMError(f"Ollama request failed after retries: {last_exc}") from last_exc


@dataclass
class LLMResponse:
    """Response from LLM."""

    text: str
    model: str
    done: bool = True
    metadata: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        """Default `metadata` to an empty dict."""
        if self.metadata is None:
            self.metadata = {}


class LLMError(Exception):
    """Error during LLM interaction."""


class CircuitOpenError(LLMError):
    """Raised fast while a circuit breaker is open (after repeated failures)."""


class OllamaClient:
    """Client for Ollama LLM server."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> None:
        """Configure Ollama base URL/model/sampling; defaults from settings."""
        self.base_url = base_url or settings.ollama_base_url
        self.model = model if model is not None else settings.llm_model
        self.temperature = temperature if temperature is not None else settings.llm_temperature
        self.max_tokens = max_tokens if max_tokens is not None else settings.llm_max_tokens

    async def generate(
        self,
        prompt: str,
        system: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        context: list[str] | None = None,
    ) -> LLMResponse:
        """Generate text using Ollama.

        Args:
            prompt: The user prompt.
            system: System prompt for the LLM.
            model: Model name (overrides default).
            temperature: Temperature (overrides default).
            max_tokens: Maximum tokens (overrides default).
            context: Optional context strings to include.

        Returns:
            LLMResponse with generated text.

        Raises:
            LLMError: If generation fails.
            CircuitOpenError: If the circuit breaker is open (subclass of LLMError).
        """
        model = model if model is not None else self.model
        temperature = temperature if temperature is not None else self.temperature
        max_tokens = max_tokens if max_tokens is not None else self.max_tokens

        # Build the full prompt
        full_prompt = prompt
        if context:
            context_str = "\n".join([f"--- Context ---\n{c}" for c in context])
            full_prompt = f"{context_str}\n\n--- Question ---\n{prompt}"

        payload = {
            "model": model,
            "prompt": full_prompt,
            "system": system or "",
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
            },
        }

        try:
            async with httpx.AsyncClient() as client:
                response = await _post_with_retries(
                    client,
                    f"{self.base_url}/api/generate",
                    json=payload,
                    timeout=settings.ollama_timeout,
                )
                data = response.json()

                return LLMResponse(
                    text=data.get("response", ""),
                    model=model,
                    done=data.get("done", True),
                    metadata={
                        "eval_count": data.get("eval_count"),
                        "eval_duration": data.get("eval_duration"),
                        "prompt_eval_count": data.get("prompt_eval_count"),
                        "prompt_eval_duration": data.get("prompt_eval_duration"),
                    },
                )
        except CircuitOpenError:
            raise  # breaker error is already an LLMError; do not rewrap
        except httpx.HTTPStatusError as e:
            logger.exception("HTTP error from Ollama")
            raise LLMError(f"Ollama HTTP error: {e}") from e
        except httpx.RequestError as e:
            logger.exception("Request error to Ollama")
            raise LLMError(f"Ollama request error: {e}") from e
        except Exception as e:
            logger.exception("Unexpected error")
            raise LLMError(f"Unexpected error: {e}") from e

    async def embed(
        self,
        text_content: str,
        model: str | None = None,
    ) -> list[float]:
        """Get embedding vector from Ollama.

        Args:
            text_content: Text to embed.
            model: Embedding model name (overrides default).

        Returns:
            List of floats representing the embedding.

        Raises:
            LLMError: If embedding fails.
            CircuitOpenError: If the circuit breaker is open (subclass of LLMError).
        """
        model = model or settings.embedding_model

        try:
            async with httpx.AsyncClient() as client:
                response = await _post_with_retries(
                    client,
                    f"{self.base_url}/api/embeddings",
                    json={
                        "model": model,
                        "prompt": text_content,
                    },
                    timeout=30.0,
                )
                data = response.json()
                return list(data.get("embedding", []))
        except CircuitOpenError:
            raise  # breaker error is already an LLMError; do not rewrap
        except Exception as e:
            logger.exception("Embedding failed")
            raise LLMError(f"Embedding failed: {e}") from e

    async def list_models(self) -> list[str]:
        """List available models on Ollama server.

        Returns:
            List of model names.
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
                data = response.json()
                return [model["name"] for model in data.get("models", [])]
        except Exception:
            logger.exception("Failed to list models")
            return []

    async def health_check(self) -> bool:
        """Check if Ollama server is healthy.

        Returns:
            True if healthy, False otherwise.
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{self.base_url}/api/tags")
                return response.status_code == 200
        except Exception:
            return False

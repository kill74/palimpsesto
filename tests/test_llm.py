"""Tests for LLM client."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx
import pytest
import respx

from palimpsesto.llm.client import LLMError, LLMResponse, OllamaClient


class TestOllamaClient:
    """Tests for OllamaClient class."""

    def test_client_creation(self) -> None:
        """Test creating an OllamaClient."""
        client = OllamaClient()

        assert client.base_url == "http://localhost:11434"
        assert client.model == "qwen2.5:14b"
        assert client.temperature == 0.1
        assert client.max_tokens == 1024

    def test_client_creation_with_custom_params(self) -> None:
        """Test creating an OllamaClient with custom parameters."""
        client = OllamaClient(
            base_url="http://custom:11434",
            model="custom-model",
            temperature=0.5,
            max_tokens=2048,
        )

        assert client.base_url == "http://custom:11434"
        assert client.model == "custom-model"
        assert client.temperature == 0.5
        assert client.max_tokens == 2048

    @pytest.mark.asyncio
    async def test_health_check_success(self) -> None:
        """Test successful health check."""
        with patch("httpx.AsyncClient.get") as mock_get:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_get.return_value = mock_response

            client = OllamaClient()
            result = await client.health_check()

            assert result is True

    @pytest.mark.asyncio
    async def test_health_check_failure(self) -> None:
        """Test failed health check."""
        with patch("httpx.AsyncClient.get") as mock_get:
            mock_get.side_effect = Exception("Connection error")

            client = OllamaClient()
            result = await client.health_check()

            assert result is False

    @pytest.mark.asyncio
    async def test_list_models_success(self) -> None:
        """Test successful model listing."""
        with patch("httpx.AsyncClient.get") as mock_get:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "models": [
                    {"name": "model1"},
                    {"name": "model2"},
                ]
            }
            mock_get.return_value = mock_response

            client = OllamaClient()
            result = await client.list_models()

            assert result == ["model1", "model2"]

    @pytest.mark.asyncio
    async def test_list_models_failure(self) -> None:
        """Test failed model listing."""
        with patch("httpx.AsyncClient.get") as mock_get:
            mock_get.side_effect = Exception("Connection error")

            client = OllamaClient()
            result = await client.list_models()

            assert result == []

    @pytest.mark.asyncio
    async def test_embed_success(self) -> None:
        """Test successful embedding."""
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"embedding": [0.1, 0.2, 0.3, 0.4, 0.5]}
            mock_post.return_value = mock_response

            client = OllamaClient()
            result = await client.embed("test text")

            assert result == [0.1, 0.2, 0.3, 0.4, 0.5]

    @pytest.mark.asyncio
    async def test_embed_failure(self) -> None:
        """Test failed embedding."""
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_post.side_effect = Exception("Connection error")

            client = OllamaClient()

            with pytest.raises(LLMError):
                await client.embed("test text")

    @pytest.mark.asyncio
    async def test_generate_success(self) -> None:
        """Test successful generation."""
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "response": "Generated text",
                "done": True,
                "eval_count": 100,
                "eval_duration": 1000000,
            }
            mock_post.return_value = mock_response

            client = OllamaClient()
            result = await client.generate("test prompt")

            assert result.text == "Generated text"
            assert result.model == "qwen2.5:14b"
            assert result.done is True
            assert result.metadata["eval_count"] == 100

    @pytest.mark.asyncio
    async def test_generate_failure(self) -> None:
        """Test failed generation."""
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_post.side_effect = Exception("Connection error")

            client = OllamaClient()

            with pytest.raises(LLMError):
                await client.generate("test prompt")

    @pytest.mark.asyncio
    async def test_generate_with_system_prompt(self) -> None:
        """Test generation with system prompt."""
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "response": "Generated text",
                "done": True,
            }
            mock_post.return_value = mock_response

            client = OllamaClient()
            result = await client.generate(
                prompt="test prompt",
                system="You are a helpful assistant",
            )

            assert result.text == "Generated text"

    @pytest.mark.asyncio
    async def test_generate_with_context(self) -> None:
        """Test generation with context."""
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "response": "Generated text",
                "done": True,
            }
            mock_post.return_value = mock_response

            client = OllamaClient()
            result = await client.generate(
                prompt="test prompt",
                context=["Context 1", "Context 2"],
            )

            assert result.text == "Generated text"

    @pytest.mark.asyncio
    async def test_generate_with_custom_model(self) -> None:
        """Test generation with custom model."""
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "response": "Generated text",
                "done": True,
            }
            mock_post.return_value = mock_response

            client = OllamaClient()
            result = await client.generate(
                prompt="test prompt",
                model="custom-model",
            )

            assert result.model == "custom-model"


class TestLLMResponse:
    """Tests for LLMResponse dataclass."""

    def test_response_creation(self) -> None:
        """Test creating an LLMResponse."""
        response = LLMResponse(
            text="Test text",
            model="test-model",
        )

        assert response.text == "Test text"
        assert response.model == "test-model"
        assert response.done is True
        assert response.metadata == {}

    def test_response_creation_with_metadata(self) -> None:
        """Test creating an LLMResponse with metadata."""
        response = LLMResponse(
            text="Test text",
            model="test-model",
            metadata={"key": "value"},
        )

        assert response.metadata == {"key": "value"}

    def test_response_creation_not_done(self) -> None:
        """Test creating an LLMResponse that's not done."""
        response = LLMResponse(
            text="Test text",
            model="test-model",
            done=False,
        )

        assert response.done is False


class TestLLMError:
    """Tests for LLMError exception."""

    def test_llm_error_creation(self) -> None:
        """Test creating an LLMError."""
        error = LLMError("Test error")

        assert str(error) == "Test error"
        assert isinstance(error, Exception)

    def test_llm_error_with_cause(self) -> None:
        """Test creating an LLMError with cause."""
        Exception("Original error")
        error = LLMError("Test error")

        assert str(error) == "Test error"
        assert isinstance(error, Exception)


class TestOllamaRetries:
    """Transient Ollama failures are retried; permanent ones are not."""

    @pytest.mark.asyncio
    @respx.mock
    async def test_retries_transient_then_succeeds(self, monkeypatch) -> None:
        from palimpsesto.config import settings
        from palimpsesto.llm.client import OllamaClient

        monkeypatch.setattr(settings, "ollama_retry_backoff", 0.0)
        route = respx.post("http://localhost:11434/api/generate").mock(
            side_effect=[
                httpx.Response(503),
                httpx.Response(200, json={"response": "ok", "done": True}),
            ]
        )
        client = OllamaClient(base_url="http://localhost:11434", model="m")
        response = await client.generate("hi")
        assert response.text == "ok"
        assert route.call_count == 2

    @pytest.mark.asyncio
    @respx.mock
    async def test_non_retryable_status_raises_immediately(self, monkeypatch) -> None:
        from palimpsesto.config import settings
        from palimpsesto.llm.client import LLMError, OllamaClient

        monkeypatch.setattr(settings, "ollama_retry_backoff", 0.0)
        route = respx.post("http://localhost:11434/api/generate").mock(
            return_value=httpx.Response(400)
        )
        client = OllamaClient(base_url="http://localhost:11434", model="m")
        with pytest.raises(LLMError):
            await client.generate("hi")
        assert route.call_count == 1

    @pytest.mark.asyncio
    @respx.mock
    async def test_exhausted_retries_raise(self, monkeypatch) -> None:
        from palimpsesto.config import settings
        from palimpsesto.llm.client import LLMError, OllamaClient

        monkeypatch.setattr(settings, "ollama_retry_backoff", 0.0)
        monkeypatch.setattr(settings, "ollama_max_retries", 2)
        route = respx.post("http://localhost:11434/api/generate").mock(
            return_value=httpx.Response(503)
        )
        client = OllamaClient(base_url="http://localhost:11434", model="m")
        with pytest.raises(LLMError):
            await client.generate("hi")
        assert route.call_count == 3  # initial + 2 retries

    @pytest.mark.asyncio
    @respx.mock
    async def test_retry_after_is_honoured(self, monkeypatch) -> None:
        import palimpsesto.llm.client as client_module
        from palimpsesto.llm.client import OllamaClient

        delays: list[float] = []

        async def _fake_sleep(seconds: float) -> None:
            delays.append(seconds)

        monkeypatch.setattr(client_module.asyncio, "sleep", _fake_sleep)
        respx.post("http://localhost:11434/api/generate").mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "7"}),
                httpx.Response(200, json={"response": "ok", "done": True}),
            ]
        )
        client = OllamaClient(base_url="http://localhost:11434", model="m")
        await client.generate("hi")
        assert delays and delays[0] == 7.0


class TestCircuitBreaker:
    """Closed -> open -> half-open -> closed/re-open."""

    def setup_method(self) -> None:
        from palimpsesto.llm.client import reset_circuit_breakers

        reset_circuit_breakers()

    @pytest.mark.asyncio
    @respx.mock
    async def test_opens_after_threshold_and_fails_fast(self, monkeypatch) -> None:
        from palimpsesto.config import settings
        from palimpsesto.llm.client import CircuitOpenError, OllamaClient

        monkeypatch.setattr(settings, "ollama_retry_backoff", 0.0)
        monkeypatch.setattr(settings, "ollama_max_retries", 0)
        monkeypatch.setattr(settings, "ollama_circuit_failure_threshold", 2)
        respx.post("http://localhost:11434/api/generate").mock(return_value=httpx.Response(503))
        client = OllamaClient(base_url="http://localhost:11434", model="m")
        for _ in range(2):
            with pytest.raises(LLMError):
                await client.generate("hi")
        # now open: fails fast without another HTTP call
        route = respx.post("http://localhost:11434/api/generate")
        before = route.call_count
        with pytest.raises(CircuitOpenError):
            await client.generate("hi")
        assert route.call_count == before

    @pytest.mark.asyncio
    @respx.mock
    async def test_half_open_trial_success_closes(self, monkeypatch) -> None:
        from palimpsesto.config import settings
        from palimpsesto.llm.client import OllamaClient, reset_circuit_breakers

        monkeypatch.setattr(settings, "ollama_retry_backoff", 0.0)
        monkeypatch.setattr(settings, "ollama_max_retries", 0)
        monkeypatch.setattr(settings, "ollama_circuit_failure_threshold", 1)
        monkeypatch.setattr(settings, "ollama_circuit_reset_seconds", 0.001)
        route = respx.post("http://localhost:11434/api/generate").mock(
            side_effect=[
                httpx.Response(503),
                httpx.Response(200, json={"response": "ok", "done": True}),
            ]
        )
        client = OllamaClient(base_url="http://localhost:11434", model="m")
        with pytest.raises(LLMError):
            await client.generate("hi")
        import asyncio

        await asyncio.sleep(0.01)  # cooldown elapsed -> half-open trial
        response = await client.generate("hi")
        assert response.text == "ok"
        assert route.call_count == 2
        # closed again: next call allowed
        route.mock(return_value=httpx.Response(200, json={"response": "ok2", "done": True}))
        assert (await client.generate("hi")).text == "ok2"
        reset_circuit_breakers()

    @pytest.mark.asyncio
    @respx.mock
    async def test_half_open_trial_failure_reopens(self, monkeypatch) -> None:
        from palimpsesto.config import settings
        from palimpsesto.llm.client import CircuitOpenError, OllamaClient, reset_circuit_breakers

        monkeypatch.setattr(settings, "ollama_retry_backoff", 0.0)
        monkeypatch.setattr(settings, "ollama_max_retries", 0)
        monkeypatch.setattr(settings, "ollama_circuit_failure_threshold", 1)
        monkeypatch.setattr(settings, "ollama_circuit_reset_seconds", 0.001)
        respx.post("http://localhost:11434/api/generate").mock(return_value=httpx.Response(503))
        client = OllamaClient(base_url="http://localhost:11434", model="m")
        with pytest.raises(LLMError):
            await client.generate("hi")
        import asyncio

        await asyncio.sleep(0.01)
        with pytest.raises(LLMError):
            await client.generate("hi")  # half-open trial fails -> re-opens
        monkeypatch.setattr(settings, "ollama_circuit_reset_seconds", 3600)
        with pytest.raises(CircuitOpenError):
            await client.generate("hi")  # still open, fails fast
        reset_circuit_breakers()

    @pytest.mark.asyncio
    @respx.mock
    async def test_cancellation_propagates_not_swallowed(self, monkeypatch) -> None:
        import asyncio

        import palimpsesto.llm.client as client_module
        from palimpsesto.llm.client import OllamaClient, reset_circuit_breakers

        reset_circuit_breakers()
        monkeypatch.setattr(client_module.random, "uniform", lambda *_a: 0.0)

        async def _cancel(_seconds: float) -> None:
            raise asyncio.CancelledError()

        monkeypatch.setattr(client_module.asyncio, "sleep", _cancel)
        respx.post("http://localhost:11434/api/generate").mock(return_value=httpx.Response(503))
        client = OllamaClient(base_url="http://localhost:11434", model="m")
        with pytest.raises(asyncio.CancelledError):
            await client.generate("hi")

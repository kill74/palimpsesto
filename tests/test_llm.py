"""Tests for LLM client."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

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

"""Tests for configuration."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimpsesto.config import Settings


class TestSettings:
    """Tests for Settings class."""

    def test_default_settings(self) -> None:
        """Test that default settings are correct."""
        settings = Settings()

        assert (
            settings.database_url
            == "postgresql+asyncpg://palimpsesto:palimpsesto_dev@localhost:5432/palimpsesto"
        )
        assert settings.ollama_base_url == "http://localhost:11434"
        assert settings.embedding_model == "bge-m3"
        assert settings.llm_model == "qwen2.5:14b"
        assert settings.nli_model == "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"
        assert settings.embedding_dim == 1024
        assert settings.retrieval_top_k == 10
        assert settings.retrieval_min_score == 0.3
        assert settings.hybrid_alpha == 0.5
        assert settings.contradiction_threshold == 0.7
        assert settings.diff_min_similarity == 0.3

    def test_settings_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that settings can be loaded from environment variables."""
        monkeypatch.setenv(
            "PALIMPSESTO_DATABASE_URL", "postgresql+asyncpg://test:test@localhost:5432/test"
        )
        monkeypatch.setenv("PALIMPSESTO_OLLAMA_BASE_URL", "http://test:11434")
        monkeypatch.setenv("PALIMPSESTO_EMBEDDING_MODEL", "test-model")

        settings = Settings()

        assert settings.database_url == "postgresql+asyncpg://test:test@localhost:5432/test"
        assert settings.ollama_base_url == "http://test:11434"
        assert settings.embedding_model == "test-model"

    def test_settings_data_dir_creation(self, tmp_path: Path) -> None:
        """Test that data directory is created."""
        test_dir = tmp_path / "test_data"

        Settings(data_dir=test_dir)

        assert test_dir.exists()
        assert test_dir.is_dir()

    def test_settings_embedding_dim(self) -> None:
        """Test embedding dimension setting."""
        settings = Settings(embedding_dim=768)

        assert settings.embedding_dim == 768

    def test_settings_retrieval_params(self) -> None:
        """Test retrieval parameters."""
        settings = Settings(
            retrieval_top_k=20,
            retrieval_min_score=0.5,
            hybrid_alpha=0.7,
        )

        assert settings.retrieval_top_k == 20
        assert settings.retrieval_min_score == 0.5
        assert settings.hybrid_alpha == 0.7

    def test_settings_llm_params(self) -> None:
        """Test LLM parameters."""
        settings = Settings(
            llm_temperature=0.5,
            llm_max_tokens=2048,
        )

        assert settings.llm_temperature == 0.5
        assert settings.llm_max_tokens == 2048

    def test_settings_contradiction_threshold(self) -> None:
        """Test contradiction threshold setting."""
        settings = Settings(contradiction_threshold=0.8)

        assert settings.contradiction_threshold == 0.8

    def test_settings_log_level(self) -> None:
        """Test log level setting."""
        settings = Settings(log_level="DEBUG")

        assert settings.log_level == "DEBUG"

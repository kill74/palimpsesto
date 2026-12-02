"""Application configuration using pydantic-settings."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_prefix="PALIMPSESTO_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # Database
    database_url: str = Field(
        default="postgresql+asyncpg://palimpsesto:palimpsesto_dev@localhost:5432/palimpsesto",
        description="PostgreSQL connection URL with pgvector",
    )

    # Ollama
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        description="Ollama server base URL",
    )

    # Models
    embedding_model: str = Field(
        default="bge-m3",
        description="Embedding model name (multilingual)",
    )
    llm_model: str = Field(
        default="qwen2.5:14b",
        description="LLM model name for generation",
    )
    nli_model: str = Field(
        default="MoritzLaurer/mDeBERTa-v3-base-mnli-xnli",
        description="NLI model name for contradiction detection",
    )

    # Embedding dimensions
    embedding_dim: int = Field(
        default=1024,
        description="Embedding vector dimension (bge-m3: 1024)",
    )

    # Retrieval
    retrieval_top_k: int = Field(
        default=10,
        description="Number of chunks to retrieve for search",
    )
    retrieval_min_score: float = Field(
        default=0.3,
        description="Minimum similarity score for retrieval",
    )
    hybrid_alpha: float = Field(
        default=0.5,
        description="Hybrid search weight (0=BM25, 1=vector)",
    )

    # Contradictions
    nli_backend: str = Field(
        default="transformers",
        description="NLI backend: transformers | ollama | fake",
    )
    contradiction_threshold: float = Field(
        default=0.7,
        description="NLI score threshold for contradiction detection",
    )

    # Diff
    diff_min_similarity: float = Field(
        default=0.3,
        description="Minimum similarity for section alignment",
    )

    # Storage
    data_dir: Path = Field(
        default=Path("./data"),
        description="Data directory for storing files",
    )

    cors_origins: list[str] = Field(
        default=["*"],
        description="CORS allowed origins; restrict in production",
    )

    environment: str = Field(default="development", description="development | production")

    require_auth: bool = Field(default=False, description="Require API key auth")
    api_key: str | None = Field(default=None, description="API key when require_auth")
    local_files_only: bool = Field(default=False, description="Offline NLI HF cache")

    # Logging
    log_level: str = Field(
        default="INFO",
        description="Logging level",
    )

    # LLM generation
    llm_temperature: float = Field(
        default=0.1,
        description="LLM temperature for generation",
    )
    llm_max_tokens: int = Field(
        default=1024,
        description="Maximum tokens for LLM generation",
    )

    @model_validator(mode="after")
    def _create_data_dir(self) -> Settings:
        """Create data directory if it doesn't exist."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self


def get_settings() -> Settings:
    """Get application settings singleton."""
    return Settings()


# Module-level settings instance
settings = get_settings()

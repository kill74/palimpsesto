"""Application configuration using pydantic-settings."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_prefix="PALIMPSESTO_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Add Docker/k8s file secrets from `PALIMPSESTO_SECRETS_DIR` (env wins).

        Args:
            settings_cls: The settings class.
            init_settings: Constructor keyword source.
            env_settings: Environment-variable source (highest precedence here).
            dotenv_settings: `.env` file source.
            file_secret_settings: Default secrets-dir source (configured via model_config).

        Returns:
            The ordered sources; a `SecretsSettingsSource` is appended when the
            secrets directory is configured. Secret files are named by field
            (`api_key`), and environment variables still take precedence.
        """
        secrets_dir = os.environ.get("PALIMPSESTO_SECRETS_DIR")
        if not secrets_dir:
            return (init_settings, env_settings, dotenv_settings, file_secret_settings)
        from pydantic_settings.sources import SecretsSettingsSource

        # files are named by FIELD (api_key, database_url, ...), not env var
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            SecretsSettingsSource(settings_cls, secrets_dir, env_prefix=""),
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
    ocr_enabled: bool = Field(default=False, description="Opt-in OCR for scanned PDF pages")
    ocr_lang: str = Field(default="por", description="Tesseract language(s) for OCR")
    ocr_low_confidence: float = Field(
        default=0.6, ge=0, le=1, description="OCR confidence below this is flagged low_confidence"
    )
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

    # Data acquisition (DA0): identifying contact placeholder for fetchers.
    contact: str = Field(
        default="palimpsesto@example.invalid",
        description="Identifying contact used in the data-fetch User-Agent (placeholder; set a real address before fetching)",
    )

    cors_origins: list[str] = Field(
        default=["*"],
        description="CORS allowed origins; restrict in production",
    )

    environment: str = Field(default="development", description="development | production")

    # Auth (WP1): `auth_mode` is the primary switch; legacy `require_auth`
    # (bool) maps to `api_key` mode when `auth_mode` stays at its default.
    auth_mode: Literal["none", "api_key", "oidc"] = Field(
        default="none",
        description="Authentication mode: none | api_key | oidc",
    )
    require_auth: bool = Field(default=False, description="Legacy: require API key auth")
    api_key: str | None = Field(default=None, description="API key for api_key mode")
    oidc_issuer: str | None = Field(default=None, description="OIDC expected `iss` claim")
    oidc_audience: str | None = Field(default=None, description="OIDC expected `aud` claim")
    oidc_jwks_url: str | None = Field(default=None, description="JWKS endpoint URL")
    oidc_algorithms: list[str] = Field(
        default_factory=lambda: ["RS256", "RS384", "RS512", "ES256"],
        description="JWT algorithm allow-list; `none` is never accepted",
    )
    oidc_tenant_claim: str = Field(
        default="tenant_id",
        description="Token claim carrying the tenant id",
    )
    oidc_roles_claim: str = Field(
        default="roles",
        description="Token claim carrying the role list",
    )
    oidc_scopes_claim: str = Field(
        default="scopes",
        description="Token claim carrying OAuth scopes",
    )
    oidc_jwks_cache_ttl: int = Field(
        default=600,
        ge=0,
        description="Seconds to cache the JWKS before refetching",
    )
    default_tenant: str = Field(
        default="default",
        description="Tenant used when auth is disabled (backwards compatible)",
    )
    require_rls: bool = Field(
        default=False,
        description=(
            "Fail fast at startup if the database role bypasses row-level "
            "security (superuser/BYPASSRLS) or migration 004_rls is missing"
        ),
    )
    local_files_only: bool = Field(default=False, description="Offline NLI HF cache")

    # WP2.2 rate limiting (in-memory; config-gated; safe backwards-compatible)
    rate_limit_enabled: bool = Field(default=False, description="Enable in-memory rate limiting")
    rate_limit_requests: int = Field(
        default=100, ge=1, description="Max requests per window per client"
    )
    rate_limit_window_seconds: int = Field(
        default=60, ge=1, description="Rate limit window (seconds)"
    )
    rate_limit_auth_requests: int = Field(
        default=20, ge=1, description="Stricter max per window for unauthenticated requests"
    )
    rate_limit_redis_url: str | None = Field(
        default=None,
        description="Redis URL for a shared rate-limit store (multi-worker); requires the [ratelimit] extra",
    )

    # Logging
    log_level: str = Field(
        default="INFO",
        description="Logging level",
    )
    otel_enabled: bool = Field(
        default=False,
        description="Enable OpenTelemetry tracing (requires the [otel] extra)",
    )
    otel_service_name: str = Field(
        default="palimpsesto", description="service.name resource attribute for traces"
    )
    otel_exporter_endpoint: str | None = Field(
        default=None, description="OTLP/HTTP trace endpoint (unset = no export)"
    )
    retention_default_days: int = Field(
        default=365, ge=0, description="Default retention window (days) for fully expired documents"
    )
    metrics_enabled: bool = Field(
        default=False,
        description="Expose Prometheus /metrics (internal network only; default off)",
    )
    log_format: Literal["text", "json"] = Field(
        default="text",
        description="Log output format: text (default) or structured json",
    )

    # Ollama/HTTP reliability
    ollama_timeout: float = Field(
        default=120.0, gt=0, description="Timeout (s) for Ollama generation calls"
    )
    ollama_max_retries: int = Field(
        default=2, ge=0, description="Retries for transient Ollama/HTTP failures"
    )
    ollama_retry_backoff: float = Field(
        default=0.5, ge=0, description="Base seconds for exponential backoff with jitter"
    )
    ollama_circuit_failure_threshold: int = Field(
        default=5, ge=1, description="Consecutive failures before the circuit opens"
    )
    ollama_circuit_reset_seconds: float = Field(
        default=30.0, gt=0, description="Cooldown before a half-open trial"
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

    @model_validator(mode="after")
    def _validate_auth_config(self) -> Settings:
        """Fail fast on unusable auth configuration (any environment)."""
        if self.auth_mode == "oidc":
            missing = [
                name
                for name, value in (
                    ("PALIMPSESTO_OIDC_ISSUER", self.oidc_issuer),
                    ("PALIMPSESTO_OIDC_AUDIENCE", self.oidc_audience),
                    ("PALIMPSESTO_OIDC_JWKS_URL", self.oidc_jwks_url),
                )
                if not value
            ]
            if missing:
                raise ValueError("auth_mode=oidc requires: " + ", ".join(missing))
        if any(alg.lower() == "none" for alg in self.oidc_algorithms):
            raise ValueError("PALIMPSESTO_OIDC_ALGORITHMS must never include 'none'")
        return self

    @model_validator(mode="after")
    def _validate_cors_config(self) -> Settings:
        """CORS allowlist: production forbids `*` origins (WP2.1)."""
        if self.environment.lower() == "production" and "*" in self.cors_origins:
            raise ValueError(
                "PALIMPSESTO_CORS_ORIGINS must not contain '*' in production; "
                "list explicit allowed origins"
            )
        return self

    @property
    def effective_auth_mode(self) -> str:
        """Resolved auth mode: `auth_mode`, or `api_key` via legacy `require_auth`."""
        if self.auth_mode != "none":
            return self.auth_mode
        return "api_key" if self.require_auth else "none"


def get_settings() -> Settings:
    """Get application settings singleton."""
    return Settings()


# Module-level settings instance
settings = get_settings()

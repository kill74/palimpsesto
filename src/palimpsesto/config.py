"""Application configuration (pydantic-settings), validated fail-fast.

Design rule: an unusable configuration must refuse to construct, not
surface later as a runtime surprise. Three mechanisms enforce that:

* Field bounds — numeric knobs carry ``ge``/``gt``/``le`` constraints
  (probabilities and weights in ``[0, 1]``, counts ``>= 1``, timeouts
  ``> 0``, embedding dimension ``> 0``), so a typo like a negative
  threshold or a zero timeout is a startup ``ValidationError``.
* Model validators — OIDC mode requires issuer/audience/JWKS URL and
  forbids the ``none`` JWT algorithm in any mode; production forbids a
  wildcard CORS origin. See ``Settings`` validators below.
* Secrets files — when ``PALIMPSESTO_SECRETS_DIR`` is set, Docker/k8s
  secret files (named by field) join the source chain after env/.env.

Precedence: constructor kwargs > environment (``PALIMPSESTO_`` prefix)
> ``.env`` file > file secrets. Construction also creates the data
directory (``_create_data_dir``), so the module-level ``settings``
instance — built at import — fails fast on an unwritable path too.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict


def _dotenv_lookup(key: str) -> str | None:
    """Read one key from the project ``.env`` file (no process env).

    ``settings_customise_sources`` runs before any source is parsed, so
    a ``PALIMPSESTO_SECRETS_DIR`` placed in ``.env`` (where every other
    ``PALIMPSESTO_*`` setting lives) would otherwise be invisible there
    while the declared field then rejected it as an extra input.
    """
    try:
        from dotenv import dotenv_values

        values = {str(k).lower(): v for k, v in dotenv_values(".env").items()}
        value = values.get(key.lower())
    except Exception:  # noqa: BLE001 - .env is optional; env/defaults still apply
        return None
    return value or None


class Settings(BaseSettings):
    """Application settings loaded from environment variables or ``.env``.

    Field defaults are the development shape (local Ollama/PostgreSQL,
    auth off, wildcard CORS). Production safety is not in the defaults
    but in the validators: OIDC misconfiguration and wildcard CORS in
    production raise ``ValueError`` (surfaced by pydantic as a
    ``ValidationError``) at construction time. ``environment`` is a free
    string — only the exact (case-insensitive) value ``"production"``
    triggers the production guards, so a typo like ``"prod"`` does not.
    """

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
        """Add Docker/k8s file secrets from ``PALIMPSESTO_SECRETS_DIR``.

        Precedence (first source wins): constructor kwargs > environment
        variables > ``.env`` file > secret files. When no secrets dir is
        configured the default source tuple is returned unchanged; when
        one is set, the default file-secret source is replaced by a
        ``SecretsSettingsSource`` rooted at that directory, so secret
        files are named by *field* (``api_key``, ``database_url``, ...)
        with no env prefix — matching how Docker/k8s mount them.

        Args:
            settings_cls: The settings class being constructed.
            init_settings: Constructor keyword source (highest precedence).
            env_settings: Environment-variable source.
            dotenv_settings: ``.env`` file source.
            file_secret_settings: Default secrets-dir source, used
                unchanged when ``PALIMPSESTO_SECRETS_DIR`` is unset.

        Returns:
            The ordered sources to read this settings instance from.
        """
        secrets_dir = os.environ.get("PALIMPSESTO_SECRETS_DIR") or _dotenv_lookup(
            "PALIMPSESTO_SECRETS_DIR"
        )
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
        repr=False,
    )

    # File secrets root (declared so the variable is accepted from
    # `.env` as well as the process environment; see
    # settings_customise_sources).
    secrets_dir: str | None = Field(
        default=None,
        description="Directory of file-backed secrets (PALIMPSESTO_SECRETS_DIR)",
    )

    # Microsoft Graph / SharePoint sync (declared so these documented
    # variables are accepted from `.env`, not only os.environ).
    graph_site_id: str | None = Field(default=None, description="SharePoint site ID for Graph sync")
    graph_drive_id: str | None = Field(
        default=None, description="SharePoint drive/library ID for Graph sync"
    )
    graph_tenant_id: str | None = Field(
        default=None, description="Tenant scope for Graph sync sessions"
    )
    graph_token: str | None = Field(
        default=None, description="Microsoft Graph bearer token for sync", repr=False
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
        gt=0,
        description="Embedding vector dimension (bge-m3: 1024)",
    )

    # Retrieval
    retrieval_top_k: int = Field(
        default=10,
        ge=1,
        description="Number of chunks to retrieve for search",
    )
    retrieval_min_score: float = Field(
        default=0.3,
        ge=0.0,
        le=1.0,
        description="Minimum similarity score for retrieval",
    )
    hybrid_alpha: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="Hybrid search weight (0=BM25, 1=vector)",
    )

    # Contradictions
    nli_backend: Literal["transformers", "ollama", "fake"] = Field(
        default="transformers",
        description="NLI backend: transformers | ollama | fake",
    )
    contradiction_threshold: float = Field(
        default=0.7,
        ge=0.0,
        le=1.0,
        description="NLI score threshold for contradiction detection",
    )

    # Diff
    diff_min_similarity: float = Field(
        default=0.3,
        ge=0.0,
        le=1.0,
        description="Minimum similarity for section alignment",
    )

    # Storage
    data_dir: Path = Field(
        default=Path("./data"),
        description="Data directory for storing files",
    )
    max_ingest_bytes: int = Field(
        default=50 * 1024 * 1024,
        ge=1,
        description="Maximum ingest source file size in bytes; larger files are rejected before parsing",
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

    environment: Literal["development", "production", "staging"] = Field(
        default="development", description="development | production | staging"
    )

    @field_validator("environment", mode="before")
    @classmethod
    def _normalize_environment(cls, value: object) -> object:
        """Normalize case/whitespace and the ``prod`` alias before Literal checks.

        Production protections key off the exact normalized value, so a
        value like ``"Production "`` must not silently bypass them.
        """
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized == "prod":
                normalized = "production"
            # Empty must FAIL the Literal check below, not silently
            # downgrade to development (which disables every
            # production guard) — a templating mishap should be loud.
            return normalized
        return value

    @field_validator("auth_mode", "log_format", "nli_backend", mode="before")
    @classmethod
    def _normalize_enum_strings(cls, value: object) -> object:
        """Strip/lowercase enum-like strings before Literal checks.

        ``PALIMPSESTO_AUTH_MODE=OIDC`` or ``PALIMPSESTO_LOG_FORMAT=JSON``
        crashed import while ``environment`` forgave case; normalize all
        of them the same way.
        """
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        """Uppercase and validate the log level name at construction."""
        if isinstance(value, str):
            normalized = value.strip().upper()
            if normalized not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
                raise ValueError(
                    f"log_level must be DEBUG/INFO/WARNING/ERROR/CRITICAL, got {value!r}"
                )
            return normalized
        return value

    @field_validator("data_dir", mode="before")
    @classmethod
    def _reject_empty_data_dir(cls, value: object) -> object:
        """Reject an empty ``data_dir`` instead of collapsing to cwd."""
        if isinstance(value, str) and not value.strip():
            raise ValueError("data_dir must not be empty")
        return value

    @field_validator("default_tenant", mode="after")
    @classmethod
    def _validate_default_tenant(cls, value: str) -> str:
        """Reject traversal-shaped default tenants.

        The default tenant becomes a filesystem path segment (ingest
        roots, snapshots) for none/api_key principals, so it gets the
        same single-segment discipline as OIDC tenant claims.
        """
        import re as _re

        if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-]*", value) or ".." in value:
            raise ValueError(
                "default_tenant must be a single segment of [A-Za-z0-9_.-] "
                f"without '..', got {value!r}"
            )
        return value

    @field_validator("ollama_base_url", mode="after")
    @classmethod
    def _validate_ollama_base_url(cls, value: str) -> str:
        """Require an absolute http(s) URL with a host at startup."""
        parts = urlsplit(value.strip())
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError(f"ollama_base_url must be an http(s) URL with a host, got {value!r}")
        return value.strip()

    @field_validator("embedding_dim", mode="after")
    @classmethod
    def _validate_embedding_dim(cls, value: int) -> int:
        """The ``chunks.embedding`` column is fixed ``Vector(1024)``.

        Any other setting passes the pipeline/retriever dimension
        checks (which compare against this setting) and then fails at
        the PostgreSQL flush/CAST instead of degrading — reject it at
        construction instead.
        """
        if value != 1024:
            raise ValueError(
                f"embedding_dim must be 1024 (fixed chunks.embedding column width), got {value}"
            )
        return value

    # Auth (WP1): `auth_mode` is the primary switch; legacy `require_auth`
    # (bool) maps to `api_key` mode when `auth_mode` stays at its default.
    auth_mode: Literal["none", "api_key", "oidc"] = Field(
        default="none",
        description="Authentication mode: none | api_key | oidc",
    )
    require_auth: bool = Field(default=False, description="Legacy: require API key auth")
    api_key: str | None = Field(default=None, description="API key for api_key mode", repr=False)
    api_key_reader: str | None = Field(
        default=None,
        description="Optional read-only API key (reader role, default tenant); distinct from the admin api_key",
        repr=False,
    )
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
    oidc_jwks_max_stale_seconds: int = Field(
        default=86400,
        ge=0,
        description="Max age of cached JWKS keys served after refresh failures; 0 fails closed on refresh failure",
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
        repr=False,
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
        default=365,
        ge=0,
        le=36500,
        description="Default retention window (days) for fully expired documents",
    )
    metrics_enabled: bool = Field(
        default=False,
        description="Expose Prometheus /metrics (internal network only; default off)",
    )
    metrics_api_key: str | None = Field(
        default=None,
        description="Optional key required (X-API-Key/Bearer) to scrape /metrics; required in production when metrics are enabled",
        repr=False,
    )
    log_format: Literal["text", "json"] = Field(
        default="text",
        description="Log output format: text (default) or structured json",
    )

    # Notifications (best-effort outbound webhooks; disabled by default)
    notification_webhook_url: str = Field(
        default="",
        description="Outbound webhook URL for event notifications; empty disables notifications",
    )
    notification_webhook_secret: str = Field(
        default="",
        description="Optional HMAC-SHA256 signing secret for webhook bodies (X-Palimpsesto-Signature)",
        repr=False,
    )
    notification_webhook_timeout_s: float = Field(
        default=5.0, gt=0, description="Timeout (s) for notification webhook POSTs"
    )
    notification_events: str = Field(
        default="",
        description="Comma-separated event types to notify on; empty means all event types",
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
        ge=0.0,
        le=2.0,
        description="LLM temperature for generation",
    )
    llm_max_tokens: int = Field(
        default=1024,
        ge=1,
        description="Maximum tokens for LLM generation",
    )

    @model_validator(mode="after")
    def _create_data_dir(self) -> Settings:
        """Create the data directory if missing (construction side effect).

        Runs on every ``Settings()`` construction — including the
        module-level ``settings`` built at import — because uploaded
        files, benchmarks and CLI flows all assume the directory exists
        before they run. Failure to create it (permissions, a file in
        the way) fails construction loudly instead of failing the first
        write.
        """
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self

    @model_validator(mode="after")
    def _validate_auth_config(self) -> Settings:
        """Fail fast on unusable auth configuration (any environment).

        ``auth_mode="oidc"`` requires issuer, audience and JWKS URL —
        all three are needed to verify a token, so a partial OIDC config
        would only fail per-request. Whenever a JWKS URL is set (any
        mode) it must use ``https`` — plain ``http`` is accepted only for
        loopback hosts (``localhost``, ``127.0.0.1``, ``::1``), so signing
        keys are never fetched over a cleartext non-local connection.
        The ``none`` algorithm (unsigned JWTs) is rejected in *every*
        mode, even when OIDC is off, so it cannot be staged accidentally.
        Raises ``ValueError`` naming the missing/invalid
        ``PALIMPSESTO_...`` variables.
        """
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
        if self.oidc_jwks_url:
            try:
                parsed = urlsplit(self.oidc_jwks_url)
                scheme = parsed.scheme.lower()
                hostname = (parsed.hostname or "").lower()
            except ValueError:
                scheme = ""
                hostname = ""
            if scheme != "https" and hostname not in {"localhost", "127.0.0.1", "::1"}:
                raise ValueError(
                    "PALIMPSESTO_OIDC_JWKS_URL must use https "
                    "(http allowed only for loopback localhost/127.0.0.1/::1)"
                )
        if any(alg.lower() == "none" for alg in self.oidc_algorithms):
            raise ValueError("PALIMPSESTO_OIDC_ALGORITHMS must never include 'none'")
        return self

    @model_validator(mode="after")
    def _validate_cors_config(self) -> Settings:
        """Forbid wildcard CORS origins in production (WP2.1).

        A ``"*"`` origin would let any website call the API with the
        API's credentials model; acceptable in local development,
        unacceptable once ``environment`` is ``"production"`` (matched
        case-insensitively, exact string only). Raises ``ValueError``.
        """
        # Strip entries first: `" * "` must not slip past the exact
        # match, and staging gets the same wildcard-CORS guard as
        # production (it serves real data through the public API too).
        origins = [origin.strip() for origin in self.cors_origins]
        if self.environment.lower() in {"production", "staging"} and "*" in origins:
            raise ValueError(
                "PALIMPSESTO_CORS_ORIGINS must not contain '*' in production; "
                "list explicit allowed origins"
            )
        return self

    @property
    def effective_auth_mode(self) -> str:
        """Return the auth mode actually in force after the legacy mapping.

        ``auth_mode`` wins when set to anything but ``"none"`` (so
        ``"oidc"`` stays OIDC even if legacy ``require_auth`` is also
        true); at the default ``"none"``, the legacy boolean
        ``require_auth=True`` maps to ``"api_key"`` for backwards
        compatibility, otherwise the result is ``"none"``.

        Returns:
            One of ``"none"``, ``"api_key"`` or ``"oidc"``.
        """
        if self.auth_mode != "none":
            return self.auth_mode
        return "api_key" if self.require_auth else "none"


def get_settings() -> Settings:
    """Construct a fresh ``Settings`` instance from the environment.

    Deliberately *not* cached: each call re-reads env/``.env``/secrets
    (and re-runs the data-directory creation), so callers get a current
    snapshot rather than the import-time one. Code that wants the shared
    process instance should use the module-level ``settings`` below.

    Returns:
        A newly validated ``Settings`` (may raise ``ValidationError``).
    """
    return Settings()


# Shared process-wide instance, built (and validated) at import time.
settings = get_settings()

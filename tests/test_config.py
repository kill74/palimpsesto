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
        """Embedding dim is pinned to the fixed Vector(1024) column width."""
        settings = Settings(embedding_dim=1024)

        assert settings.embedding_dim == 1024
        with pytest.raises(ValueError, match="embedding_dim must be 1024"):
            Settings(embedding_dim=768)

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


class TestAuthSettings:
    """WP1: auth mode settings and validation."""

    def test_auth_defaults(self) -> None:
        """Defaults keep current behaviour: no auth, default tenant."""
        settings = Settings()

        assert settings.auth_mode == "none"
        assert settings.effective_auth_mode == "none"
        assert settings.default_tenant == "default"
        assert settings.oidc_issuer is None
        assert "RS256" in settings.oidc_algorithms

    def test_legacy_require_auth_maps_to_api_key(self) -> None:
        """`require_auth=true` (legacy) resolves to api_key mode."""
        settings = Settings(require_auth=True, api_key="k")

        assert settings.auth_mode == "none"  # unchanged
        assert settings.effective_auth_mode == "api_key"

    def test_explicit_auth_mode_wins_over_legacy(self) -> None:
        """Explicit `auth_mode` overrides legacy `require_auth`."""
        settings = Settings(
            auth_mode="oidc",
            require_auth=True,
            oidc_issuer="i",
            oidc_audience="a",
            oidc_jwks_url="https://idp.example.com/.well-known/jwks.json",
        )

        assert settings.effective_auth_mode == "oidc"

    def test_jwks_http_remote_rejected(self) -> None:
        """Plain-http JWKS on a remote host is rejected (any mode)."""
        with pytest.raises(ValueError, match="PALIMPSESTO_OIDC_JWKS_URL"):
            Settings(oidc_jwks_url="http://idp.example.com/.well-known/jwks.json")

    def test_jwks_http_remote_rejected_in_oidc_mode(self) -> None:
        """Plain-http JWKS on a remote host is rejected in oidc mode."""
        with pytest.raises(ValueError, match="PALIMPSESTO_OIDC_JWKS_URL"):
            Settings(
                auth_mode="oidc",
                oidc_issuer="https://idp.example.com",
                oidc_audience="palimpsesto",
                oidc_jwks_url="http://idp.example.com/.well-known/jwks.json",
            )

    @pytest.mark.parametrize(
        "url",
        [
            "http://localhost:8080/.well-known/jwks.json",
            "http://127.0.0.1:8080/.well-known/jwks.json",
            "http://[::1]:8080/.well-known/jwks.json",
        ],
    )
    def test_jwks_http_loopback_allowed(self, url: str) -> None:
        """Plain-http JWKS is allowed only for loopback hosts."""
        settings = Settings(
            auth_mode="oidc",
            oidc_issuer="i",
            oidc_audience="a",
            oidc_jwks_url=url,
        )

        assert settings.oidc_jwks_url == url

    def test_jwks_https_allowed(self) -> None:
        """Https JWKS URL constructs."""
        settings = Settings(oidc_jwks_url="https://idp.example.com/jwks.json")

        assert settings.oidc_jwks_url == "https://idp.example.com/jwks.json"

    def test_jwks_unparseable_rejected(self) -> None:
        """A JWKS URL without https/loopback is rejected, not silently used."""
        with pytest.raises(ValueError, match="PALIMPSESTO_OIDC_JWKS_URL"):
            Settings(oidc_jwks_url="jwks.json")

    def test_oidc_requires_issuer_audience_jwks(self) -> None:
        """Incomplete OIDC config fails fast at construction."""
        with pytest.raises(ValueError, match="PALIMPSESTO_OIDC_ISSUER"):
            Settings(auth_mode="oidc")

    def test_oidc_full_config_ok(self) -> None:
        """Complete OIDC config constructs."""
        settings = Settings(
            auth_mode="oidc",
            oidc_issuer="https://idp.example.com",
            oidc_audience="palimpsesto",
            oidc_jwks_url="https://idp.example.com/.well-known/jwks.json",
        )

        assert settings.effective_auth_mode == "oidc"

    def test_alg_none_never_allowed(self) -> None:
        """`alg=none` in the allow-list is rejected."""
        with pytest.raises(ValueError, match="none"):
            Settings(oidc_algorithms=["RS256", "none"])


class TestProductionAuthValidation:
    """WP1: production config must refuse auth_mode=none."""

    @pytest.fixture(autouse=True)
    def _patch_settings(self, monkeypatch: pytest.MonkeyPatch):
        """Run against the shared module-level settings instance."""
        from palimpsesto.api import auth as auth_mod

        monkeypatch.setattr(auth_mod.settings, "environment", "production")
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "none")
        monkeypatch.setattr(auth_mod.settings, "require_auth", False)
        monkeypatch.setattr(auth_mod.settings, "api_key", None)
        monkeypatch.setattr(auth_mod.settings, "cors_origins", ["https://a.example"])
        monkeypatch.setattr(
            auth_mod.settings,
            "database_url",
            "postgresql+asyncpg://app:S3cure!Pass@db:5432/palimpsesto",
        )
        yield

    @staticmethod
    def _problems() -> list[str]:
        from palimpsesto.api.auth import validate_production_config

        return validate_production_config()

    @staticmethod
    def _set(monkeypatch: pytest.MonkeyPatch, **kwargs: object) -> None:
        from palimpsesto.config import settings as app_settings

        for key, value in kwargs.items():
            monkeypatch.setattr(app_settings, key, value)

    def test_production_rejects_auth_none(self) -> None:
        assert any("AUTH_MODE" in p for p in self._problems()), self._problems()

    def test_production_rejects_legacy_require_auth_without_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from palimpsesto.config import settings as app_settings

        self._set(monkeypatch, require_auth=True)  # legacy -> api_key, no key

        problems = self._problems()

        assert app_settings.effective_auth_mode == "api_key"
        assert any("AUTH_MODE" in p for p in problems), problems

    def test_production_accepts_api_key_with_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._set(monkeypatch, auth_mode="api_key", api_key="secret-key")

        problems = self._problems()

        assert not any("AUTH_MODE" in p for p in problems), problems

    def test_production_accepts_oidc(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._set(
            monkeypatch,
            auth_mode="oidc",
            oidc_issuer="https://idp.example.com",
            oidc_audience="palimpsesto",
            oidc_jwks_url="https://idp.example.com/jwks.json",
        )

        problems = self._problems()

        assert not any("AUTH_MODE" in p for p in problems), problems

    def test_development_allows_auth_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._set(monkeypatch, environment="development")

        assert self._problems() == [], self._problems()

    def test_production_requires_rls(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._set(
            monkeypatch,
            auth_mode="api_key",
            api_key="secret-key",
            require_rls=False,
            rate_limit_enabled=True,
        )

        assert any("REQUIRE_RLS" in p for p in self._problems()), self._problems()

    def test_production_requires_rate_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._set(
            monkeypatch,
            auth_mode="api_key",
            api_key="secret-key",
            require_rls=True,
            rate_limit_enabled=False,
        )

        assert any("RATE_LIMIT_ENABLED" in p for p in self._problems()), self._problems()

    def test_production_requires_metrics_key_when_metrics_enabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._set(
            monkeypatch,
            auth_mode="api_key",
            api_key="secret-key",
            require_rls=True,
            rate_limit_enabled=True,
            metrics_enabled=True,
            metrics_api_key=None,
        )

        assert any("METRICS_API_KEY" in p for p in self._problems()), self._problems()

    def test_production_passes_when_all_hardening_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._set(
            monkeypatch,
            auth_mode="api_key",
            api_key="a" * 32 + "-admin-key-value",
            require_rls=True,
            rate_limit_enabled=True,
            metrics_enabled=True,
            metrics_api_key="m" * 32 + "-metrics-key-value",
            # avoids the dev-password substring heuristic (incl. "postgres" in scheme)
            database_url="custom-driver://app:S3cure!Pass@db:5432/palimpsesto",
        )

        assert self._problems() == [], self._problems()


class TestNotificationSettings:
    """Webhook notification settings default to disabled."""

    def test_notification_defaults_disabled(self) -> None:
        """Defaults: no webhook URL, no secret, no filter, 5s timeout."""
        settings = Settings()

        assert settings.notification_webhook_url == ""
        assert settings.notification_webhook_secret == ""
        assert settings.notification_webhook_timeout_s == 5.0
        assert settings.notification_events == ""

    def test_notification_settings_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Notification settings load from PALIMPSESTO_NOTIFICATION_* env vars."""
        monkeypatch.setenv("PALIMPSESTO_NOTIFICATION_WEBHOOK_URL", "https://hooks.example.test/x")
        monkeypatch.setenv("PALIMPSESTO_NOTIFICATION_WEBHOOK_SECRET", "s3cret")
        monkeypatch.setenv("PALIMPSESTO_NOTIFICATION_WEBHOOK_TIMEOUT_S", "2.5")
        monkeypatch.setenv("PALIMPSESTO_NOTIFICATION_EVENTS", "version.created")

        settings = Settings()

        assert settings.notification_webhook_url == "https://hooks.example.test/x"
        assert settings.notification_webhook_secret == "s3cret"
        assert settings.notification_webhook_timeout_s == 2.5
        assert settings.notification_events == "version.created"

    def test_notification_timeout_must_be_positive(self) -> None:
        """A zero/negative webhook timeout is rejected at construction."""
        with pytest.raises(ValueError, match="notification_webhook_timeout_s"):
            Settings(notification_webhook_timeout_s=0)


def test_secrets_dir_reads_file_backed_secrets(tmp_path, monkeypatch) -> None:
    """Secrets can come from files (`*_FILE` style) via PALIMPSESTO_SECRETS_DIR."""
    from palimpsesto.config import Settings

    (tmp_path / "api_key").write_text("file-secret", encoding="utf-8")
    monkeypatch.setenv("PALIMPSESTO_SECRETS_DIR", str(tmp_path))
    monkeypatch.delenv("PALIMPSESTO_API_KEY", raising=False)
    settings = Settings(_env_file=None)
    assert settings.api_key == "file-secret"
    # env var wins over the file
    monkeypatch.setenv("PALIMPSESTO_API_KEY", "env-secret")
    assert Settings(_env_file=None).api_key == "env-secret"

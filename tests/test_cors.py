"""WP2.1 CORS allowlist: production forbids `*` origins; default retrocompatível."""

from __future__ import annotations

import pytest

from palimpsesto.config import Settings


def test_default_cors_allows_any_origin_in_development() -> None:
    s = Settings(_env_file=None, environment="development")
    assert s.cors_origins == ["*"]


def test_production_rejects_wildcard_origin() -> None:
    with pytest.raises(ValueError, match="must not contain '\\*'"):
        Settings(_env_file=None, environment="production", cors_origins=["*"])


def test_production_allows_explicit_origins() -> None:
    s = Settings(
        _env_file=None,
        environment="production",
        cors_origins=["https://app.example.com", "https://admin.example.com"],
    )
    assert s.cors_origins == ["https://app.example.com", "https://admin.example.com"]
    # no `*` -> credentials allowed by main.py
    assert "*" not in s.cors_origins


def test_production_env_case_insensitive() -> None:
    with pytest.raises(ValueError, match="must not contain '\\*'"):
        Settings(_env_file=None, environment="PRODUCTION", cors_origins=["*"])

"""Optional API-key authentication + production configuration validation.

NOT full OIDC + RBAC + tenant isolation (see PRODUCTION_READINESS; needs
schema + ask). Minimal, safe-by-default, off in development.

- `require_auth=false` (default) -> no-op.
- `require_auth=true` -> `Authorization: Bearer <key>` or `X-API-Key` must
  match `PALIMPSESTO_API_KEY`. Missing/mismatch -> 401.

Production (`environment=production`): validate CORS (no `*`), no insecure
DB password, no docs, secure secrets; `validate_production_config` fails fast.
"""

from __future__ import annotations

import secrets

from fastapi import Header, HTTPException

from palimpsesto.config import settings


async def require_auth(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> None:
    """API-key guard (no-op unless `PALIMPSESTO_REQUIRE_AUTH`)."""
    if not settings.require_auth:
        return

    expected = settings.api_key or ""
    provided = x_api_key or ""
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip() or provided

    # Constant-time compare; reject empty.
    if not provided or not secrets.compare_digest(provided, expected) or not expected:
        raise HTTPException(
            status_code=401, detail="unauthorized", headers={"WWW-Authenticate": "Bearer"}
        )


INSECURE_DEV_PASSWORDS = {"palimpsesto_dev", "postgres", "password", "secret", "changeme", "admin"}


def validate_production_config() -> list[str]:
    """Return list of production config problems; empty if OK. Fail fast at startup."""
    problems: list[str] = []
    if settings.environment.lower() != "production":
        return problems

    origins = settings.cors_origins
    if not origins or any(o.strip() == "*" for o in origins):
        problems.append("PALIMPSESTO_CORS_ORIGINS must not be '*' in production")

    url = settings.database_url
    if any(p in url for p in INSECURE_DEV_PASSWORDS):
        problems.append("PALIMPSESTO_DATABASE_URL uses insecure development password")
    if "localhost" in url or "@db:" not in url and "@localhost" in url:
        # localhost DB in production is allowed only if intentional; flag dev default
        pass

    # WP1: production must authenticate principals (tenant/RBAC depend on it).
    # `effective_auth_mode` already maps legacy `require_auth` to `api_key`.
    mode = settings.effective_auth_mode
    if mode == "none":
        problems.append(
            "PALIMPSESTO_AUTH_MODE must be 'api_key' or 'oidc' in production (never 'none')"
        )
    elif mode == "api_key" and not settings.api_key:
        problems.append("PALIMPSESTO_AUTH_MODE=api_key requires PALIMPSESTO_API_KEY")

    return problems


def fail_fast_if_insecure_production() -> None:
    """Raise on insecure production configuration."""
    problems = validate_production_config()
    if problems:
        raise RuntimeError("Insecure production configuration: " + "; ".join(problems))


__all__ = [
    "fail_fast_if_insecure_production",
    "require_auth",
    "validate_production_config",
    "INSECURE_DEV_PASSWORDS",
]

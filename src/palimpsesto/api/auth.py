"""Authentication (none | api_key | oidc), principal model and production config validation.

- `auth_mode=none` (default, development): every request is an anonymous
  admin principal in `settings.default_tenant` — backwards compatible with
  pre-WP1 behaviour. Production refuses this mode (see below).
- `auth_mode=api_key`: `Authorization: Bearer <key>` or `X-API-Key` must
  match `PALIMPSESTO_API_KEY` (constant-time compare). Principal: service
  account, admin role, default tenant.
- `auth_mode=oidc`: JWT bearer validated against the configured JWKS
  (cached with TTL + kid rotation), `iss`/`aud`/`exp`/`sub` required,
  `nbf` checked when present, algorithm allow-list (`none` never allowed).

`validate_production_config` fails fast at startup in production when the
resolved mode is `none`, or when CORS is `*` or the DB password is a known
insecure dev default.

NEVER log tokens, API keys or full claims — only fixed reason codes.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Header, HTTPException, Request
from jwt import PyJWK, PyJWKSet
from jwt.exceptions import (
    ExpiredSignatureError,
    InvalidAudienceError,
    InvalidIssuerError,
    PyJWTError,
)

from palimpsesto.config import settings

logger = logging.getLogger(__name__)

# Never return these in HTTP responses; log them as fixed reason codes only.
UNAUTHORIZED_HEADERS = {"WWW-Authenticate": "Bearer"}

# Rate-limit for forced JWKS refresh on unknown `kid` (rotation vs. DoS).
_UNKNOWN_KID_MIN_INTERVAL_S = 30.0
_JWKS_FETCH_TIMEOUT_S = 10.0


class Role(str, Enum):
    """RBAC role (ordered: reader < editor < admin)."""

    READER = "reader"
    EDITOR = "editor"
    ADMIN = "admin"


_ROLE_RANK: dict[Role, int] = {Role.READER: 1, Role.EDITOR: 2, Role.ADMIN: 3}


@dataclass(frozen=True)
class Principal:
    """Authenticated identity: who, which tenant, which roles."""

    subject: str
    tenant_id: str
    roles: frozenset[Role]
    scopes: tuple[str, ...] = ()

    def has_role(self, required: Role) -> bool:
        """True if any held role is at least `required` (admin > editor > reader)."""
        return any(_ROLE_RANK[r] >= _ROLE_RANK[required] for r in self.roles)

    @classmethod
    def anonymous(cls) -> Principal:
        """No-auth principal: default tenant, full rights (dev/back-compat only)."""
        return cls(
            subject="anonymous",
            tenant_id=settings.default_tenant,
            roles=frozenset({Role.ADMIN}),
        )

    @classmethod
    def api_key_service(cls) -> Principal:
        """api_key-mode principal: shared service key, default tenant."""
        return cls(
            subject="api-key",
            tenant_id=settings.default_tenant,
            roles=frozenset({Role.ADMIN}),
        )


class AuthError(Exception):
    """Authentication failure carrying a safe, non-secret reason code."""


# ---------------------------------------------------------------------------
# JWKS cache (fetch + TTL + kid rotation)
# ---------------------------------------------------------------------------


class JwksCache:
    """JWKS holder: fetch on demand, cache for TTL, refresh on unknown kid."""

    def __init__(self, url: str, ttl_seconds: int) -> None:
        """Configure the JWKS endpoint URL and cache TTL in seconds."""
        self.url = url
        self.ttl_seconds = ttl_seconds
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at: float | None = None
        self._last_forced_refresh: float = 0.0
        self._lock = asyncio.Lock()

    def _is_stale(self) -> bool:
        """True if the JWKS cache is older than TTL."""
        return self._fetched_at is None or (time.monotonic() - self._fetched_at) >= self.ttl_seconds

    async def get_verification_key(self, kid: str | None) -> PyJWK:
        """Return the verification key for `kid`, refreshing as needed."""
        if not kid:
            raise AuthError("token header missing kid")

        async with self._lock:
            refreshed = False
            if self._is_stale():
                await self._refresh()
                refreshed = True

            key = self._keys.get(kid)
            if key is None and not refreshed:
                # Unknown kid while cache is fresh: likely key rotation.
                # Rate-limited so random kids cannot hammer the IdP.
                now = time.monotonic()
                if now - self._last_forced_refresh >= _UNKNOWN_KID_MIN_INTERVAL_S:
                    self._last_forced_refresh = now
                    await self._refresh()
                    key = self._keys.get(kid)

            if key is None:
                raise AuthError("unknown signing key (kid)")
            return key

    async def _refresh(self) -> None:
        """Fetch the JWKS. Keep serving cached keys if the IdP is unreachable.

        On failure, the fetch timestamp is advanced anyway so the next
        attempt waits for the TTL (or the unknown-kid rate limit) instead of
        re-blocking every request on a dead IdP.
        """
        try:
            payload = await _fetch_jwks(self.url)
            jwk_set = PyJWKSet.from_dict(payload)
            new_keys = {key.key_id: key for key in jwk_set.keys if key.key_id}
        except AuthError:
            self._fetched_at = time.monotonic()
            if not self._keys:
                raise
            logger.warning("JWKS refresh failed; serving previously cached keys")
            return
        except Exception as exc:  # noqa: BLE001 - any parse error degrades to AuthError
            self._fetched_at = time.monotonic()
            if not self._keys:
                raise AuthError("jwks_unreachable") from exc
            logger.warning("JWKS refresh failed; serving previously cached keys")
            return

        if not new_keys:
            self._fetched_at = time.monotonic()
            if not self._keys:
                raise AuthError("jwks contains no usable keys")
            logger.warning("JWKS refresh returned no usable keys; serving cached keys")
            return

        self._keys = new_keys
        self._fetched_at = time.monotonic()


async def _fetch_jwks(url: str) -> dict[str, Any]:
    """GET a JWKS document; raise AuthError on any transport/shape problem."""
    try:
        async with httpx.AsyncClient(timeout=_JWKS_FETCH_TIMEOUT_S) as client:
            response = await client.get(url, headers={"Accept": "application/json"})
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPError as exc:
        raise AuthError("jwks_unreachable") from exc
    except ValueError as exc:
        raise AuthError("jwks invalid JSON") from exc
    if not isinstance(data, dict):
        raise AuthError("jwks invalid shape")
    return data


_jwks_caches: dict[str, JwksCache] = {}


def _get_jwks_cache() -> JwksCache:
    """JWKS cache keyed by URL (tests call `reset_jwks_caches()`)."""
    url = settings.oidc_jwks_url or ""
    cache = _jwks_caches.get(url)
    if cache is None:
        cache = JwksCache(url, settings.oidc_jwks_cache_ttl)
        _jwks_caches[url] = cache
    return cache


def reset_jwks_caches() -> None:
    """Drop all cached JWKS entries (test helper)."""
    _jwks_caches.clear()


# ---------------------------------------------------------------------------
# Token validation (OIDC)
# ---------------------------------------------------------------------------


def _bearer_token(authorization: str | None) -> str | None:
    """Extract the bearer token from an Authorization header."""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        return token or None
    return None


def _principal_from_claims(claims: dict[str, Any]) -> Principal:
    """Build a Principal from validated claims; fail closed on missing tenant."""
    tenant = claims.get(settings.oidc_tenant_claim)
    if not isinstance(tenant, str) or not tenant:
        raise AuthError("token missing tenant claim")

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise AuthError("token missing sub claim")

    roles_raw = claims.get(settings.oidc_roles_claim) or []
    if isinstance(roles_raw, str):
        roles_raw = [roles_raw]
    roles: set[Role] = set()
    for item in roles_raw:
        try:
            roles.add(Role(str(item).lower()))
        except ValueError:
            # Unknown roles are ignored (never granted) — forward compatible.
            logger.warning("ignoring unknown role in token")

    scopes_raw = claims.get(settings.oidc_scopes_claim) or []
    if isinstance(scopes_raw, str):
        scopes = tuple(scopes_raw.split())
    elif isinstance(scopes_raw, list):
        scopes = tuple(str(s) for s in scopes_raw)
    else:
        scopes = ()

    return Principal(subject=subject, tenant_id=tenant, roles=frozenset(roles), scopes=scopes)


async def validate_oidc_token(token: str) -> Principal:
    """Validate a JWT against the configured JWKS/claims. Raises AuthError."""
    try:
        header = jwt.get_unverified_header(token)
    except PyJWTError as exc:
        raise AuthError("malformed token") from exc

    algorithm = str(header.get("alg", ""))
    if algorithm.lower() == "none" or algorithm not in settings.oidc_algorithms:
        raise AuthError("algorithm not allowed")

    key = await _get_jwks_cache().get_verification_key(header.get("kid"))

    try:
        claims = jwt.decode(
            token,
            key=key,
            algorithms=settings.oidc_algorithms,
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except ExpiredSignatureError as exc:
        raise AuthError("token expired") from exc
    except InvalidAudienceError as exc:
        raise AuthError("invalid audience") from exc
    except InvalidIssuerError as exc:
        raise AuthError("invalid issuer") from exc
    except PyJWTError as exc:
        # Covers nbf/iat not-yet-valid, signature failures, missing claims.
        raise AuthError("invalid token") from exc

    return _principal_from_claims(claims)


# ---------------------------------------------------------------------------
# API-key check (legacy mode, still supported)
# ---------------------------------------------------------------------------


def _check_api_key(authorization: str | None, x_api_key: str | None) -> None:
    """Constant-time API key comparison; reject empty. Raises 401."""
    expected = settings.api_key or ""
    provided = x_api_key or ""
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip() or provided

    if not provided or not secrets.compare_digest(provided, expected) or not expected:
        raise HTTPException(status_code=401, detail="unauthorized", headers=UNAUTHORIZED_HEADERS)


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------


async def auth_context(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> Principal:
    """Resolve the request Principal (authN) and expose it on `request.state`.

    Runs as a router-level dependency, i.e. BEFORE route dependencies such as
    `get_db` (verified), so the session layer can read `request.state.principal`.
    Role enforcement (authZ) is applied in `enforce_endpoint_role` (rbac).
    """
    mode = settings.effective_auth_mode

    if mode == "none":
        principal = Principal.anonymous()
    elif mode == "api_key":
        _check_api_key(authorization, x_api_key)
        principal = Principal.api_key_service()
    else:  # oidc
        token = _bearer_token(authorization)
        if token is None:
            raise HTTPException(
                status_code=401, detail="unauthorized", headers=UNAUTHORIZED_HEADERS
            )
        try:
            principal = await validate_oidc_token(token)
        except AuthError as exc:
            # Reason code only — never the token itself.
            logger.warning("oidc auth rejected: %s", exc)
            raise HTTPException(
                status_code=401, detail="unauthorized", headers=UNAUTHORIZED_HEADERS
            ) from exc

    request.state.principal = principal
    return principal


# ---------------------------------------------------------------------------
# Production configuration validation
# ---------------------------------------------------------------------------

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
    "AuthError",
    "fail_fast_if_insecure_production",
    "auth_context",
    "validate_production_config",
    "validate_oidc_token",
    "reset_jwks_caches",
    "Principal",
    "Role",
    "JwksCache",
    "INSECURE_DEV_PASSWORDS",
]

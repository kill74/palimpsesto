"""Authentication (none | api_key | oidc), principal model, and prod checks.

Three mutually exclusive modes, resolved by ``settings.effective_auth_mode``
(the legacy ``require_auth`` flag maps to ``api_key``):

- ``none`` (default, development only): every request becomes an anonymous
  admin principal in ``settings.default_tenant``. This preserves pre-auth
  behaviour for local development and tests, and is refused at startup in
  production (see ``validate_production_config``) because tenant isolation
  and RBAC are meaningless without an identity.
- ``api_key``: ``Authorization: Bearer <key>`` or ``X-API-Key`` must match
  ``PALIMPSESTO_API_KEY`` (admin tier) or the optional read-only
  ``PALIMPSESTO_API_KEY_READER`` (reader tier) under a constant-time
  comparison. The admin principal is a shared service account (admin,
  default tenant); the reader principal is a shared ``api-key-reader``
  service account (reader role, default tenant). There is no per-caller
  attribution, by construction of the mode.
- ``oidc``: a JWT bearer token is validated against the configured JWKS
  (cached with a TTL, refreshed on unknown ``kid`` for rotation), requiring
  ``iss``/``aud``/``exp``/``sub`` and checking ``nbf`` when present, under
  an algorithm allow-list that never accepts ``none``. The tenant claim
  (``settings.oidc_tenant_claim``, default ``tenant_id``) is mandatory:
  a token without a tenant is rejected rather than defaulted, so a
  misconfigured identity provider cannot silently collapse tenants into
  the default tenant.

Principal lifecycle: ``auth_context`` is the single authentication
dependency. It runs as a router-level dependency (via
``enforce_endpoint_role`` in ``palimpsesto.api.rbac``) *before* route
dependencies such as ``get_db``, stores the resolved ``Principal`` on
``request.state.principal``, and returns it. Tenant-scoped sessions,
admin-data tenant binding, and RBAC all read that attribute; nobody else
may construct a principal per-request. Role *authorization* is separate
and lives in ``rbac.py``.

Failure semantics: every authentication failure is a generic
``401 {"detail": "unauthorized"}`` with a ``WWW-Authenticate: Bearer``
header -- the response never reveals which check failed (no oracle for
probing keys, issuers, or kid values). Internally, ``AuthError`` carries
a fixed reason code suitable for logs.

SECURITY INVARIANT: never log tokens, API keys, or full claims -- only
fixed reason codes and, in the RBAC layer, the principal subject.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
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

# The only challenge header ever sent. Fixed by design: echoing the
# internal AuthError reason in a response would turn 401s into an oracle.
UNAUTHORIZED_HEADERS = {"WWW-Authenticate": "Bearer"}

# Rate-limit for forced JWKS refresh on unknown `kid` (rotation vs. DoS).
_UNKNOWN_KID_MIN_INTERVAL_S = 30.0
_JWKS_FETCH_TIMEOUT_S = 10.0


class Role(str, Enum):
    """RBAC role, ordered reader < editor < admin.

    Ordering is semantic, not just declaration order:
    ``Principal.has_role`` compares ranks, so holding ``admin`` satisfies
    editor and reader requirements, and unknown role strings from tokens
    are never coerced into a role (see ``_principal_from_claims``).
    """

    READER = "reader"
    EDITOR = "editor"
    ADMIN = "admin"


_ROLE_RANK: dict[Role, int] = {Role.READER: 1, Role.EDITOR: 2, Role.ADMIN: 3}


@dataclass(frozen=True)
class Principal:
    """Authenticated identity for one request: who, which tenant, what role.

    Instances are created only by ``auth_context`` (or its test/``none``
    helpers) and travel on ``request.state.principal`` for the lifetime
    of the request. Frozen so downstream code can trust that the identity
    checked by RBAC is the identity the tenant-scoped session binds to.

    Attributes:
        subject: Stable caller identity (OIDC ``sub``, or ``anonymous`` /
            ``api-key`` for the non-OIDC modes). Safe to log; it is the
            only identity field the RBAC layer logs.
        tenant_id: Tenant the session and RLS policy are bound to. In
            OIDC mode this comes from the mandatory tenant claim.
        roles: Granted roles; may be empty for a validly authenticated
            but unprivileged token, which then fails closed at RBAC.
        scopes: OAuth scopes from the token, carried for future
            fine-grained checks; not consulted by current enforcement.
    """

    subject: str
    tenant_id: str
    roles: frozenset[Role]
    scopes: tuple[str, ...] = ()

    def has_role(self, required: Role) -> bool:
        """Check whether any held role ranks at or above ``required``.

        Args:
            required: Minimum role the endpoint demands (admin > editor
                > reader).

        Returns:
            True if at least one held role satisfies the requirement.
            A principal with no roles always returns False (fail closed),
            and an unrecognized stored role cannot occur because unknown
            token roles are dropped at construction time.
        """
        return any(_ROLE_RANK[r] >= _ROLE_RANK[required] for r in self.roles)

    @classmethod
    def anonymous(cls) -> Principal:
        """Build the ``none``-mode principal: default tenant, admin role.

        Returns:
            An ``anonymous`` principal. Production startup refuses
            ``none`` mode, so reaching this in production means the
            startup check was bypassed (e.g. by mounting the app without
            lifespan) -- callers must not treat it as authenticated.
        """
        return cls(
            subject="anonymous",
            tenant_id=settings.default_tenant,
            roles=frozenset({Role.ADMIN}),
        )

    @classmethod
    def api_key_service(cls) -> Principal:
        """Build the shared-service principal for ``api_key`` mode.

        Returns:
            An ``api-key`` principal with admin role in the default
            tenant. Every holder of the one shared key maps to this same
            identity, so audit trails in this mode attribute actions to
            the deployment, not to an individual caller.
        """
        return cls(
            subject="api-key",
            tenant_id=settings.default_tenant,
            roles=frozenset({Role.ADMIN}),
        )


class AuthError(Exception):
    """Authentication failure carrying a safe, non-secret reason code.

    The message is a fixed reason string (``token expired``, ``malformed
    token``, ``jwks_unreachable``, ...) that may be logged but is never
    returned to the client: ``auth_context`` collapses every ``AuthError``
    into the same generic 401. Messages must therefore never embed token,
    key, or claim values.
    """


# ---------------------------------------------------------------------------
# JWKS cache (fetch + TTL + kid rotation)
# ---------------------------------------------------------------------------


class JwksCache:
    """Cache JWKS keys per ``kid`` with TTL expiry and rotation handling.

    The cache trades freshness for availability deliberately, within a
    bound: an unreachable identity provider degrades to serving
    previously fetched keys (once any exist) only while they were fetched
    within ``settings.oidc_jwks_max_stale_seconds``; stale-beyond-bound
    (or a zero bound) fails closed. All refresh paths are serialized by
    an ``asyncio.Lock``, so concurrent requests share one fetch and
    cannot interleave cache replacements.
    """

    def __init__(self, url: str, ttl_seconds: int) -> None:
        """Initialize the cache for one JWKS endpoint.

        Args:
            url: JWKS document URL. May be empty in misconfigured
                deployments; the first fetch then fails as unreachable
                rather than at construction time.
            ttl_seconds: Seconds a fetched key set stays fresh. Zero
                means every lookup is stale and refetches.
        """
        self.url = url
        self.ttl_seconds = ttl_seconds
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at: float | None = None
        self._keys_fetched_at: float | None = None
        self._last_forced_refresh: float = 0.0
        self._lock = asyncio.Lock()

    def _is_stale(self) -> bool:
        """Check whether no fetch has happened or the TTL has elapsed.

        Returns:
            True when the cache was never populated, or its last fetch
            (successful or failed -- see ``_refresh``) is at least
            ``ttl_seconds`` old on the monotonic clock.
        """
        return self._fetched_at is None or (time.monotonic() - self._fetched_at) >= self.ttl_seconds

    def _can_serve_stale_keys(self) -> bool:
        """Check whether cached keys may still be served after a refresh failure.

        Returns:
            True only when a successful fetch happened
            (``_keys_fetched_at`` is set, and keys exist), the configured
            stale bound is positive, and the keys were fetched within
            that bound on the monotonic clock. A bound of zero always
            fails closed.
        """
        if self._keys_fetched_at is None or not self._keys:
            return False
        max_stale = settings.oidc_jwks_max_stale_seconds
        return max_stale > 0 and (time.monotonic() - self._keys_fetched_at) <= max_stale

    async def get_verification_key(self, kid: str | None) -> PyJWK:
        """Return the verification key for ``kid``, refreshing as needed.

        Args:
            kid: Key id from the unverified JWT header. Required: tokens
                without one are rejected before any cache access, because
                guessing a key would weaken algorithm/key binding.

        Returns:
            The ``PyJWK`` for ``kid``. A fresh-cache miss triggers at
            most one forced refresh per
            ``_UNKNOWN_KID_MIN_INTERVAL_S`` so random kids from an
            attacker cannot turn key rotation handling into an IdP
            amplification loop.

        Raises:
            AuthError: ``token header missing kid`` if ``kid`` is empty,
                ``unknown signing key (kid)`` if it is still unknown
                after any permitted refresh, or a refresh failure when
                the cache has never been populated.
        """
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
        """Fetch the JWKS document and atomically replace the cached keys.

        Failure mode is availability-first only within the stale bound:
        on transport, parse, or empty-document failure the previous keys
        keep serving only when ``_can_serve_stale_keys`` holds (keys were
        successfully fetched within
        ``settings.oidc_jwks_max_stale_seconds``), and the fetch timestamp
        is advanced anyway, so the next attempt waits for the TTL (or the
        unknown-kid rate limit) instead of re-blocking every request on a
        dead IdP. ``_keys_fetched_at`` advances only on a successful
        refresh, so failed attempts never extend the stale window. With
        no usable stale keys the same failures raise ``AuthError`` (fail
        closed: there is nothing trustworthy-fresh to verify with).

        Raises:
            AuthError: When the refresh fails and stale keys may not be
                served (never fetched, bound exceeded, or bound is zero),
                preserving the original ``AuthError`` / ``jwks contains
                no usable keys`` / ``jwks_unreachable`` reason.
        """
        try:
            payload = await _fetch_jwks(self.url)
            jwk_set = PyJWKSet.from_dict(payload)
            new_keys = {key.key_id: key for key in jwk_set.keys if key.key_id}
        except AuthError:
            self._fetched_at = time.monotonic()
            if not self._can_serve_stale_keys():
                raise
            logger.warning("JWKS refresh failed; serving previously cached keys", exc_info=True)
            return
        except Exception as exc:  # noqa: BLE001 - any parse error degrades to AuthError
            self._fetched_at = time.monotonic()
            if not self._can_serve_stale_keys():
                raise AuthError("jwks_unreachable") from exc
            logger.warning("JWKS refresh failed; serving previously cached keys", exc_info=True)
            return

        if not new_keys:
            self._fetched_at = time.monotonic()
            if not self._can_serve_stale_keys():
                raise AuthError("jwks contains no usable keys")
            logger.warning("JWKS refresh returned no usable keys; serving cached keys")
            return

        self._keys = new_keys
        now = time.monotonic()
        self._fetched_at = now
        self._keys_fetched_at = now


async def _fetch_jwks(url: str) -> dict[str, Any]:
    """Fetch and JSON-decode one JWKS document from ``url``.

    Args:
        url: JWKS endpoint URL from settings.

    Returns:
        The decoded JSON object. Shape validation beyond "is an object"
        is left to ``PyJWKSet.from_dict`` in the caller, so unusable
        payloads degrade there rather than here.

    Raises:
        AuthError: ``jwks_unreachable`` on any transport or HTTP-status
            error (bounded by ``_JWKS_FETCH_TIMEOUT_S``), ``jwks invalid
            JSON`` on a decode failure, or ``jwks invalid shape`` when
            the top-level value is not an object.
    """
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
    """Return the process-wide JWKS cache for the configured URL.

    Returns:
        The cache keyed by ``settings.oidc_jwks_url`` (empty string when
        unset), created on first use with ``oidc_jwks_cache_ttl``. Keying
        by URL keeps successive configurations in tests from serving each
        other's keys; ``reset_jwks_caches`` clears the registry.
    """
    url = settings.oidc_jwks_url or ""
    cache = _jwks_caches.get(url)
    if cache is None:
        cache = JwksCache(url, settings.oidc_jwks_cache_ttl)
        _jwks_caches[url] = cache
    return cache


def reset_jwks_caches() -> None:
    """Drop every cached JWKS entry.

    Test helper: forces the next validation to refetch, which is how
    tests simulate rotation and IdP outages without restarting the
    process. Production code must not call this (it would defeat the
    availability fallback described on ``JwksCache``).
    """
    _jwks_caches.clear()


# ---------------------------------------------------------------------------
# Token validation (OIDC)
# ---------------------------------------------------------------------------


def _bearer_token(authorization: str | None) -> str | None:
    """Extract the token from a ``Bearer`` Authorization header.

    Args:
        authorization: Raw header value, or None when absent.

    Returns:
        The stripped token, or None when the header is missing, uses a
        different scheme, or carries an empty credential. Scheme matching
        is case-insensitive, per RFC 7235. No validation happens here:
        an extracted token is still unverified until
        ``validate_oidc_token`` succeeds.
    """
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        return token or None
    return None


def _principal_from_claims(claims: dict[str, Any]) -> Principal:
    """Build a ``Principal`` from already signature-validated claims.

    Args:
        claims: Decoded JWT claims. Callers must have verified the
            signature first (``validate_oidc_token`` does); this helper
            performs only shape/presence checks.

    Returns:
        A principal whose tenant and subject came from the configured
        tenant claim and ``sub``. Role names are lowercased and matched
        against ``Role``; unknown roles are logged and dropped -- never
        granted -- so a typo or a future role in the IdP fails closed
        instead of being coerced. Scopes accept either a
        space-delimited string or a list, mirroring common IdP shapes.

    Raises:
        AuthError: ``token missing tenant claim`` or
            ``token missing sub claim`` when either value is absent,
            empty, or not a string. There is deliberately no fallback
            to ``settings.default_tenant``: silently defaulting would
            merge a misconfigured tenant into the default tenant.
    """
    tenant = claims.get(settings.oidc_tenant_claim)
    if not isinstance(tenant, str) or not tenant:
        raise AuthError("token missing tenant claim")
    # The tenant becomes a filesystem path segment (ingest roots) and a
    # database scope: reject anything that could traverse (`a/../victim`,
    # absolute paths) or smuggle separators/control characters past the
    # snapshot segment sanitizer, which the ingest root does not apply.
    if (
        len(tenant) > 64
        or tenant in {".", ".."}
        or ".." in tenant
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-]*", tenant)
    ):
        raise AuthError("token invalid tenant claim")

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise AuthError("token missing sub claim")

    roles_raw = claims.get(settings.oidc_roles_claim) or []
    if isinstance(roles_raw, str):
        roles_raw = [roles_raw]
    if not isinstance(roles_raw, (list, tuple)):
        # A dict/int/etc. roles claim is malformed: iterating a dict
        # would grant roles from its keys, and iterating an int 500s.
        # Fail closed with the generic auth failure, never a 500.
        raise AuthError("token invalid roles claim")
    roles: set[Role] = set()
    for item in roles_raw:
        if not isinstance(item, str):
            raise AuthError("token invalid roles claim")
        try:
            roles.add(Role(item.lower()))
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
    """Validate a JWT against the configured JWKS and required claims.

    Args:
        token: Compact JWT from the ``Authorization: Bearer`` header.

    Returns:
        The principal built from the verified claims (see
        ``_principal_from_claims`` for claim requirements).

    Raises:
        AuthError: With a fixed reason code -- ``malformed token``,
            ``algorithm not allowed`` (including ``none``, which is
            rejected even if misconfigured into the allow-list),
            ``token expired``, ``invalid audience``, ``invalid issuer``,
            or ``invalid token`` (signature failure, missing required
            claim, or not-yet-valid ``nbf``/``iat``). Key-resolution
            failures propagate from ``JwksCache.get_verification_key``.
            The caller must collapse all of these into one generic 401.
    """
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


def _secrets_equal(provided: str, expected: str) -> bool:
    """Constant-time equality that tolerates non-ASCII credentials.

    ``secrets.compare_digest`` on ``str`` raises ``TypeError`` for any
    non-ASCII character (header bytes arrive latin-1-decoded), which
    turned a garbage credential into a 500. Hashing both sides to
    fixed-length digests keeps the comparison constant-time, hides the
    expected length, and accepts arbitrary characters on either side.
    """
    if not expected:
        return False
    provided_digest = hashlib.sha256(provided.encode("utf-8")).digest()
    expected_digest = hashlib.sha256(expected.encode("utf-8")).digest()
    return secrets.compare_digest(provided_digest, expected_digest)


def _check_api_key(authorization: str | None, x_api_key: str | None) -> str:
    """Verify the presented API key against settings, failing closed.

    Args:
        authorization: Raw ``Authorization`` header; a non-empty
            ``Bearer`` credential takes precedence over ``X-API-Key``.
        x_api_key: Raw ``X-API-Key`` header.

    Returns:
        The matched tier: ``"admin"`` when the credential matches
        ``settings.api_key``, otherwise ``"reader"`` when it matches the
        optional ``settings.api_key_reader``. Both comparisons (when
        configured) are performed before deciding, so timing does not
        reveal which tier a guess matched.

    Raises:
        HTTPException: 401 ``unauthorized`` when no credential is
            presented, when it matches neither configured key, or when
            no key is configured at all. Comparison is constant-time
            (``secrets.compare_digest``) and an unset/empty expected key
            never matches, so a misconfigured deployment rejects instead
            of accepting an empty credential.
    """
    expected_admin = settings.api_key or ""
    expected_reader = settings.api_key_reader or ""
    provided = x_api_key or ""
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip() or provided

    # Perform both comparisons (when configured) before deciding; an
    # unset/empty expected key never matches (per-key guard).
    admin_match = _secrets_equal(provided, expected_admin)
    reader_match = _secrets_equal(provided, expected_reader)

    if provided and admin_match:
        return "admin"
    if provided and reader_match:
        return "reader"

    # Reason-code only (never credential material): key guessing must
    # be visible in logs/operators' dashboards.
    logger.warning("api-key authentication rejected")
    raise HTTPException(status_code=401, detail="unauthorized", headers=UNAUTHORIZED_HEADERS)


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------


async def auth_context(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> Principal:
    """Resolve the request principal (authentication) for this request.

    Runs as a router-level dependency (through ``enforce_endpoint_role``),
    i.e. *before* route dependencies such as ``get_db``, and stores the
    result on ``request.state.principal`` so the tenant-scoped session
    layer can bind the session's tenant. Role authorization is a separate
    step in ``enforce_endpoint_role`` (``palimpsesto.api.rbac``); this
    function answers only "who is calling, in which tenant".

    Args:
        request: Current request; mutated to carry ``state.principal``.
        authorization: Raw ``Authorization`` header, if present.
        x_api_key: Raw ``X-API-Key`` header, if present (api_key mode).

    Returns:
        The authenticated principal, also stored on
        ``request.state.principal``.

    Raises:
        HTTPException: Generic 401 ``unauthorized`` for every
            authentication failure in ``api_key`` and ``oidc`` modes
            (missing credential, bad key, bad token). The specific
            ``AuthError`` reason is logged server-side only, never
            returned, so 401 responses cannot be used as a probing
            oracle. ``none`` mode never raises.
    """
    mode = settings.effective_auth_mode

    if mode == "none":
        principal = Principal.anonymous()
    elif mode == "api_key":
        tier = _check_api_key(authorization, x_api_key)
        if tier == "reader":
            principal = Principal(
                subject="api-key-reader",
                tenant_id=settings.default_tenant,
                roles=frozenset({Role.READER}),
            )
        else:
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

# Known development passwords. Matched as substrings of the database URL
# (see validate_production_config), so this is a heuristic tripwire for
# shipped dev defaults, not a password-strength check.
INSECURE_DEV_PASSWORDS = {"palimpsesto_dev", "postgres", "password", "secret", "changeme", "admin"}


def validate_production_config() -> list[str]:
    """List insecure production settings; empty when safe to start.

    Returns:
        Human-readable problems: wildcard/empty CORS origins, a database
        URL containing a known development password, resolved auth mode
        ``none`` (tenant/RBAC depend on a real principal), ``api_key``
        mode without a configured key, ``require_rls`` disabled,
        ``rate_limit_enabled`` disabled, or metrics enabled without
        ``metrics_api_key``. Outside production this always returns an
        empty list. ``effective_auth_mode`` already maps the legacy
        ``require_auth`` flag to ``api_key``.
    """
    problems: list[str] = []
    # Staging serves real data through the public API: same guards.
    if settings.environment.lower() not in {"production", "staging"}:
        return problems

    origins = settings.cors_origins
    if not origins or any(o.strip() == "*" for o in origins):
        problems.append("PALIMPSESTO_CORS_ORIGINS must not be '*' in production")

    # Inspect ONLY the password component: substring-matching the whole
    # URL would flag every `postgresql://` URL ("postgres" is in the
    # scheme), making production startup impossible.
    from urllib.parse import urlsplit

    password = urlsplit(settings.database_url).password or ""
    if password and any(p in password for p in INSECURE_DEV_PASSWORDS):
        problems.append("PALIMPSESTO_DATABASE_URL uses insecure development password")

    # Tenant isolation and RBAC are only meaningful with a real
    # principal, so production must authenticate. (The settings model
    # validator additionally rejects `*` CORS and unusable OIDC config
    # at load time; this pass re-checks at startup for a single report.)
    mode = settings.effective_auth_mode
    if mode == "none":
        problems.append(
            "PALIMPSESTO_AUTH_MODE must be 'api_key' or 'oidc' in production (never 'none')"
        )
    elif mode == "api_key" and not settings.api_key:
        problems.append("PALIMPSESTO_AUTH_MODE=api_key requires PALIMPSESTO_API_KEY")

    if not settings.require_rls:
        problems.append("PALIMPSESTO_REQUIRE_RLS must be true in production")

    if not settings.rate_limit_enabled:
        problems.append("PALIMPSESTO_RATE_LIMIT_ENABLED must be true in production")

    if settings.metrics_enabled and not settings.metrics_api_key:
        problems.append(
            "PALIMPSESTO_METRICS_ENABLED requires PALIMPSESTO_METRICS_API_KEY in production"
        )

    # Credential hygiene: trivially weak keys are refused, and every
    # configured key must be distinct — a reader key equal to the admin
    # key silently authenticates as admin (admin comparison wins),
    # collapsing the tier separation with no warning.
    configured_keys = {
        "PALIMPSESTO_API_KEY": settings.api_key,
        "PALIMPSESTO_API_KEY_READER": settings.api_key_reader,
        "PALIMPSESTO_METRICS_API_KEY": settings.metrics_api_key,
    }
    present = {name: value for name, value in configured_keys.items() if value}
    for name, value in present.items():
        if len(value) < 32:
            problems.append(f"{name} must be at least 32 characters in production")
    seen_values: dict[str, str] = {}
    for name, value in present.items():
        if value in seen_values:
            problems.append(
                f"{name} must differ from {seen_values[value]} in production (duplicate credential)"
            )
        seen_values[value] = name

    return problems


def fail_fast_if_insecure_production() -> None:
    """Abort startup when ``validate_production_config`` reports problems.

    Raises:
        RuntimeError: Listing every problem found, so one boot attempt
            surfaces the full remediation list instead of one fix per
            restart. Called from the lifespan after the database probe.
    """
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

"""WP1: OIDC/JWT authentication + principal model unit tests.

JWKS is mocked with respx (no real network). RSA keys are generated once
per module. Covers: valid claims, expired/aud/iss/nbf, alg allow-list
(`none`, HS256 rejected), kid handling, JWKS caching + rotation, role
hierarchy, auth-context modes, and secret-free logging.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from jwt.algorithms import RSAAlgorithm
from starlette.requests import Request

from palimpsesto.api import auth as auth_mod
from palimpsesto.api.auth import (
    AuthError,
    Principal,
    Role,
    auth_context,
    reset_jwks_caches,
    validate_oidc_token,
)

JWKS_URL = "https://idp.example.com/.well-known/jwks.json"
ISSUER = "https://idp.example.com"
AUDIENCE = "palimpsesto"


@pytest.fixture(scope="module")
def rsa_keypair() -> tuple[Any, dict[str, Any]]:
    """RSA signing key + JWKS document (kid=k1)."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
    return private_key, {"keys": [jwk]}


@pytest.fixture
def oidc_env(monkeypatch: pytest.MonkeyPatch, rsa_keypair: tuple[Any, dict[str, Any]]):
    """Configure oidc mode on the shared settings + fresh JWKS caches."""
    monkeypatch.setattr(auth_mod.settings, "auth_mode", "oidc")
    monkeypatch.setattr(auth_mod.settings, "oidc_issuer", ISSUER)
    monkeypatch.setattr(auth_mod.settings, "oidc_audience", AUDIENCE)
    monkeypatch.setattr(auth_mod.settings, "oidc_jwks_url", JWKS_URL)
    monkeypatch.setattr(auth_mod.settings, "oidc_jwks_cache_ttl", 600)
    monkeypatch.setattr(auth_mod.settings, "oidc_jwks_max_stale_seconds", 86400)
    monkeypatch.setattr(auth_mod.settings, "oidc_algorithms", ["RS256", "RS384", "RS512", "ES256"])
    reset_jwks_caches()
    yield rsa_keypair
    reset_jwks_caches()


@pytest.fixture
def mock_jwks():
    """Respx context: every test gets isolated JWKS mocks."""
    with respx.mock:
        yield respx


def mint(
    private_key: Any,
    *,
    kid: str | None = "k1",
    algorithm: str = "RS256",
    drop: frozenset[str] = frozenset(),
    **overrides: Any,
) -> str:
    """Mint a JWT with sensible defaults; `drop` removes claim names."""
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "sub": "user-1",
        "tenant_id": "acme",
        "roles": ["editor"],
        "scopes": ["read", "write"],
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(hours=1),
    }
    for name in drop:
        claims.pop(name, None)
    claims.update(overrides)
    headers: dict[str, str] = {}
    if kid is not None:
        headers["kid"] = kid
    key: Any = private_key
    if algorithm.startswith("HS"):
        key = b"0123456789abcdef0123456789abcdef"  # 32-byte HMAC test secret
    return jwt.encode(claims, key, algorithm=algorithm, headers=headers)


def base64url(data: dict[str, Any]) -> str:
    """Minimal base64url encoder for hand-crafted tokens (alg=none test)."""
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def make_request() -> Request:
    """Bare ASGI request with working `.state`."""
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/documents",
            "raw_path": b"/documents",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 1234),
            "server": ("test", 80),
            "scheme": "http",
        }
    )


class TestOidcTokenValidation:
    """`validate_oidc_token` acceptance/rejection matrix."""

    async def test_valid_token_returns_principal(
        self, oidc_env, mock_jwks: respx.MockRouter
    ) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key)

        principal = await validate_oidc_token(token)

        assert principal.subject == "user-1"
        assert principal.tenant_id == "acme"
        assert principal.roles == frozenset({Role.EDITOR})
        assert principal.scopes == ("read", "write")
        assert principal.has_role(Role.READER)
        assert principal.has_role(Role.EDITOR)
        assert not principal.has_role(Role.ADMIN)

    async def test_expired_token_rejected(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key, exp=datetime.now(UTC) - timedelta(minutes=5))

        with pytest.raises(AuthError, match="expired"):
            await validate_oidc_token(token)

    async def test_wrong_audience_rejected(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key, aud="someone-else")

        with pytest.raises(AuthError, match="audience"):
            await validate_oidc_token(token)

    async def test_wrong_issuer_rejected(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key, iss="https://evil.example.com")

        with pytest.raises(AuthError, match="issuer"):
            await validate_oidc_token(token)

    async def test_nbf_in_future_rejected(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key, nbf=datetime.now(UTC) + timedelta(minutes=5))

        with pytest.raises(AuthError, match="invalid token"):
            await validate_oidc_token(token)

    async def test_alg_none_rejected(self, oidc_env, mock_jwks) -> None:
        _private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        header = base64url({"alg": "none", "kid": "k1"})
        payload = base64url({"sub": "user-1", "tenant_id": "acme"})
        token = f"{header}.{payload}."

        with pytest.raises(AuthError, match="algorithm not allowed"):
            await validate_oidc_token(token)

    async def test_hs256_rejected_by_allowlist(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key, algorithm="HS256")

        with pytest.raises(AuthError, match="algorithm not allowed"):
            await validate_oidc_token(token)

    async def test_missing_sub_rejected(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key, drop=frozenset({"sub"}))

        with pytest.raises(AuthError, match="invalid token"):
            await validate_oidc_token(token)

    async def test_missing_tenant_claim_rejected(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key, drop=frozenset({"tenant_id"}))

        with pytest.raises(AuthError, match="tenant claim"):
            await validate_oidc_token(token)

    async def test_missing_kid_rejected(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key, kid=None)

        with pytest.raises(AuthError, match="kid"):
            await validate_oidc_token(token)

    async def test_unknown_kid_rejected(self, oidc_env, mock_jwks) -> None:
        _private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        token = mint(other_key, kid="not-in-jwks")

        with pytest.raises(AuthError, match="kid"):
            await validate_oidc_token(token)

    async def test_malformed_token_rejected(self, oidc_env, mock_jwks) -> None:
        _private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)

        with pytest.raises(AuthError, match="malformed"):
            await validate_oidc_token("not-a-jwt")

    async def test_unknown_role_is_never_granted(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key, roles=["editor", "superuser"])

        principal = await validate_oidc_token(token)

        assert principal.roles == frozenset({Role.EDITOR})

    async def test_jwks_is_cached_across_tokens(self, oidc_env, mock_jwks) -> None:
        private_key, jwks = oidc_env
        route = mock_jwks.get(JWKS_URL).respond(200, json=jwks)

        await validate_oidc_token(mint(private_key))
        await validate_oidc_token(mint(private_key, sub="user-2"))

        assert route.call_count == 1, "JWKS must be fetched once within the TTL"

    async def test_rotation_unknown_kid_forces_refresh(self, oidc_env, mock_jwks) -> None:
        """A fresh cache holding only k1 refetches once when k2 appears."""
        private_key, jwks = oidc_env
        new_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        new_jwk = json.loads(RSAAlgorithm.to_jwk(new_key.public_key()))
        new_jwk.update({"kid": "k2", "use": "sig", "alg": "RS256"})
        mock_jwks.get(JWKS_URL).mock(
            side_effect=[
                httpx.Response(200, json=jwks),
                httpx.Response(200, json={"keys": [jwks["keys"][0], new_jwk]}),
            ]
        )

        await validate_oidc_token(mint(private_key, kid="k1"))  # populates cache
        principal = await validate_oidc_token(mint(new_key, kid="k2"))

        assert principal.subject == "user-1"

    async def test_idp_outage_serves_cached_keys(
        self, oidc_env, mock_jwks, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        private_key, jwks = oidc_env
        monkeypatch.setattr(auth_mod.settings, "oidc_jwks_cache_ttl", 0)  # always refetch
        mock_jwks.get(JWKS_URL).mock(
            side_effect=[
                httpx.Response(200, json=jwks),
                httpx.Response(503),
            ]
        )

        await validate_oidc_token(mint(private_key))  # warm the cache
        principal = await validate_oidc_token(mint(private_key))  # IdP now down

        assert principal.tenant_id == "acme"


class TestAuthContextModes:
    """`auth_context` dependency across none / api_key / oidc modes."""

    @pytest.fixture(autouse=True)
    def _mode(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "none")
        monkeypatch.setattr(auth_mod.settings, "require_auth", False)
        monkeypatch.setattr(auth_mod.settings, "api_key", None)
        monkeypatch.setattr(auth_mod.settings, "api_key_reader", None)
        monkeypatch.setattr(auth_mod.settings, "default_tenant", "default")
        yield

    async def test_none_mode_yields_anonymous_admin(self) -> None:
        request = make_request()

        principal = await auth_context(request)

        assert principal.subject == "anonymous"
        assert principal.tenant_id == "default"
        assert principal.has_role(Role.ADMIN)
        assert request.state.principal is principal

    async def test_api_key_mode_accepts_valid_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "api_key")
        monkeypatch.setattr(auth_mod.settings, "api_key", "s3cret-key")
        request = make_request()

        principal = await auth_context(request, x_api_key="s3cret-key")

        assert principal.subject == "api-key"
        assert principal.tenant_id == "default"

    async def test_api_key_mode_rejects_wrong_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "api_key")
        monkeypatch.setattr(auth_mod.settings, "api_key", "s3cret-key")
        request = make_request()

        with pytest.raises(HTTPException) as exc_info:
            await auth_context(request, authorization="Bearer wrong")

        assert exc_info.value.status_code == 401

    async def test_api_key_mode_rejects_missing_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "api_key")
        monkeypatch.setattr(auth_mod.settings, "api_key", "s3cret-key")
        request = make_request()

        with pytest.raises(HTTPException) as exc_info:
            await auth_context(request)

        assert exc_info.value.status_code == 401

    def test_check_api_key_returns_tier(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(auth_mod.settings, "api_key", "admin-key")
        monkeypatch.setattr(auth_mod.settings, "api_key_reader", "reader-key")

        assert auth_mod._check_api_key(None, "admin-key") == "admin"
        assert auth_mod._check_api_key("Bearer admin-key", None) == "admin"
        assert auth_mod._check_api_key(None, "reader-key") == "reader"
        assert auth_mod._check_api_key("Bearer reader-key", None) == "reader"
        with pytest.raises(HTTPException) as exc_info:
            auth_mod._check_api_key(None, "wrong-key")
        assert exc_info.value.status_code == 401

    async def test_api_key_reader_yields_reader_principal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "api_key")
        monkeypatch.setattr(auth_mod.settings, "api_key", "admin-key")
        monkeypatch.setattr(auth_mod.settings, "api_key_reader", "reader-key")
        request = make_request()

        principal = await auth_context(request, x_api_key="reader-key")

        assert principal.subject == "api-key-reader"
        assert principal.tenant_id == "default"
        assert principal.roles == frozenset({Role.READER})
        assert principal.has_role(Role.READER)
        assert not principal.has_role(Role.EDITOR)
        assert not principal.has_role(Role.ADMIN)
        assert request.state.principal is principal

    async def test_api_key_admin_still_yields_admin_principal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "api_key")
        monkeypatch.setattr(auth_mod.settings, "api_key", "admin-key")
        monkeypatch.setattr(auth_mod.settings, "api_key_reader", "reader-key")
        request = make_request()

        principal = await auth_context(request, authorization="Bearer admin-key")

        assert principal.subject == "api-key"
        assert principal.roles == frozenset({Role.ADMIN})

    async def test_oidc_mode_without_bearer_is_401(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "oidc")
        monkeypatch.setattr(auth_mod.settings, "oidc_issuer", ISSUER)
        monkeypatch.setattr(auth_mod.settings, "oidc_audience", AUDIENCE)
        monkeypatch.setattr(auth_mod.settings, "oidc_jwks_url", JWKS_URL)
        request = make_request()

        with pytest.raises(HTTPException) as exc_info:
            await auth_context(request)

        assert exc_info.value.status_code == 401


class TestSecretFreeLogging:
    """Tokens and API keys must never appear in log records."""

    async def test_bearer_token_never_logged(
        self,
        oidc_env,
        mock_jwks,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        token = mint(private_key)
        expired = mint(private_key, exp=datetime.now(UTC) - timedelta(minutes=1))

        with caplog.at_level(logging.DEBUG):
            await auth_context(make_request(), authorization=f"Bearer {token}")
            with pytest.raises(HTTPException):
                await auth_context(make_request(), authorization=f"Bearer {expired}")

        assert token not in caplog.text
        assert expired not in caplog.text

    async def test_api_key_never_logged(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "api_key")
        monkeypatch.setattr(auth_mod.settings, "api_key", "s3cret-key")

        with caplog.at_level(logging.DEBUG):
            await auth_context(make_request(), x_api_key="s3cret-key")
            with pytest.raises(HTTPException):
                await auth_context(make_request(), x_api_key="wrong-key")

        assert "s3cret-key" not in caplog.text


class TestJwksFailureModes:
    """JWKS refresh degrades safely: stale keys are served, empty cache fails."""

    async def test_unknown_kid_refresh_is_rate_limited(
        self, oidc_env, mock_jwks: respx.MockRouter
    ) -> None:
        private_key, jwks = oidc_env
        route = mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        await validate_oidc_token(mint(private_key, kid="k1"))  # warm cache
        for _ in range(2):
            with pytest.raises(AuthError, match="kid"):
                await validate_oidc_token(mint(other_key, kid="k2"))
        # one initial fetch + one forced refresh; the second attempt is rate limited
        assert route.call_count == 2

    async def test_refresh_auth_error_without_cache_propagates(
        self, oidc_env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _down(_url: str) -> dict[str, Any]:
            raise AuthError("jwks_unreachable")

        monkeypatch.setattr(auth_mod, "_fetch_jwks", _down)
        with pytest.raises(AuthError, match="jwks_unreachable"):
            await auth_mod.JwksCache(JWKS_URL, 600).get_verification_key("k1")

    async def test_refresh_parse_error_serves_cached_keys(
        self, oidc_env, mock_jwks: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        await validate_oidc_token(mint(private_key))  # warm cache

        async def _boom(_url: str) -> dict[str, Any]:
            raise RuntimeError("bad payload")

        monkeypatch.setattr(auth_mod, "_fetch_jwks", _boom)
        monkeypatch.setattr(auth_mod.settings, "oidc_jwks_cache_ttl", 0)
        assert (await validate_oidc_token(mint(private_key))).tenant_id == "acme"

    async def test_refresh_parse_error_without_cache_is_auth_error(
        self, oidc_env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _boom(_url: str) -> dict[str, Any]:
            raise RuntimeError("bad payload")

        monkeypatch.setattr(auth_mod, "_fetch_jwks", _boom)
        with pytest.raises(AuthError, match="jwks_unreachable"):
            await auth_mod.JwksCache(JWKS_URL, 600).get_verification_key("k1")

    async def test_empty_jwks_without_cache_is_auth_error(
        self, oidc_env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _no_kid(_url: str) -> dict[str, Any]:
            return {"keys": [{"kty": "oct", "k": "c2VjcmV0"}]}  # no kid -> unusable

        monkeypatch.setattr(auth_mod, "_fetch_jwks", _no_kid)
        with pytest.raises(AuthError, match="no usable keys"):
            await auth_mod.JwksCache(JWKS_URL, 600).get_verification_key("k1")

    async def test_empty_jwks_serves_cached_keys(
        self, oidc_env, mock_jwks: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        await validate_oidc_token(mint(private_key))

        async def _no_kid(_url: str) -> dict[str, Any]:
            return {"keys": [{"kty": "oct", "k": "c2VjcmV0"}]}  # no kid -> unusable

        monkeypatch.setattr(auth_mod, "_fetch_jwks", _no_kid)
        monkeypatch.setattr(auth_mod.settings, "oidc_jwks_cache_ttl", 0)
        assert (await validate_oidc_token(mint(private_key))).subject == "user-1"

    async def test_stale_keys_served_within_bound_after_failure(
        self, oidc_env, mock_jwks: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        cache = auth_mod.JwksCache(JWKS_URL, 0)  # ttl 0: every lookup refetches
        await cache.get_verification_key("k1")  # successful fetch stamps _keys_fetched_at
        assert cache._keys_fetched_at is not None
        cache._keys_fetched_at = time.monotonic() - 10  # fetched 10s ago, bound is 1h
        monkeypatch.setattr(auth_mod.settings, "oidc_jwks_max_stale_seconds", 3600)

        async def _down(_url: str) -> dict[str, Any]:
            raise AuthError("jwks_unreachable")

        monkeypatch.setattr(auth_mod, "_fetch_jwks", _down)

        key = await cache.get_verification_key("k1")
        assert key.key_id == "k1"

    async def test_stale_keys_rejected_after_bound(
        self, oidc_env, mock_jwks: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        cache = auth_mod.JwksCache(JWKS_URL, 0)
        await cache.get_verification_key("k1")
        cache._keys_fetched_at = time.monotonic() - 7200  # fetched 2h ago, bound is 1h
        monkeypatch.setattr(auth_mod.settings, "oidc_jwks_max_stale_seconds", 3600)

        async def _down(_url: str) -> dict[str, Any]:
            raise AuthError("jwks_unreachable")

        monkeypatch.setattr(auth_mod, "_fetch_jwks", _down)

        with pytest.raises(AuthError, match="jwks_unreachable"):
            await cache.get_verification_key("k1")

    async def test_stale_keys_rejected_when_max_stale_zero(
        self, oidc_env, mock_jwks: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        cache = auth_mod.JwksCache(JWKS_URL, 0)
        await cache.get_verification_key("k1")
        monkeypatch.setattr(auth_mod.settings, "oidc_jwks_max_stale_seconds", 0)

        async def _boom(_url: str) -> dict[str, Any]:
            raise RuntimeError("bad payload")

        monkeypatch.setattr(auth_mod, "_fetch_jwks", _boom)

        with pytest.raises(AuthError, match="jwks_unreachable"):
            await cache.get_verification_key("k1")

    async def test_stale_keys_rejected_after_bound_on_empty_jwks(
        self, oidc_env, mock_jwks: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _private_key, jwks = oidc_env
        mock_jwks.get(JWKS_URL).respond(200, json=jwks)
        cache = auth_mod.JwksCache(JWKS_URL, 0)
        await cache.get_verification_key("k1")
        cache._keys_fetched_at = time.monotonic() - 7200
        monkeypatch.setattr(auth_mod.settings, "oidc_jwks_max_stale_seconds", 3600)

        async def _no_kid(_url: str) -> dict[str, Any]:
            return {"keys": [{"kty": "oct", "k": "c2VjcmV0"}]}  # no kid -> unusable

        monkeypatch.setattr(auth_mod, "_fetch_jwks", _no_kid)

        with pytest.raises(AuthError, match="no usable keys"):
            await cache.get_verification_key("k1")

    async def test_jwks_invalid_json_is_auth_error(self, oidc_env, mock_jwks) -> None:
        mock_jwks.get(JWKS_URL).respond(200, text="not json")
        with pytest.raises(AuthError, match="invalid JSON"):
            await auth_mod._fetch_jwks(JWKS_URL)

    async def test_jwks_invalid_shape_is_auth_error(self, oidc_env, mock_jwks) -> None:
        mock_jwks.get(JWKS_URL).respond(200, json=["not", "a", "dict"])
        with pytest.raises(AuthError, match="invalid shape"):
            await auth_mod._fetch_jwks(JWKS_URL)


class TestPrincipalClaims:
    """Claim-shape normalisation in `_principal_from_claims`."""

    def test_roles_and_scopes_accept_strings(self) -> None:
        principal = auth_mod._principal_from_claims(
            {"tenant_id": "t", "sub": "s", "roles": "editor", "scopes": "read write"}
        )
        assert principal.roles == frozenset({Role.EDITOR})
        assert principal.scopes == ("read", "write")

    def test_scopes_accept_list_and_reject_other_types(self) -> None:
        listed = auth_mod._principal_from_claims(
            {"tenant_id": "t", "sub": "s", "scopes": ["read", "write"]}
        )
        assert listed.scopes == ("read", "write")
        missing = auth_mod._principal_from_claims({"tenant_id": "t", "sub": "s", "scopes": 3})
        assert missing.scopes == ()

    def test_missing_tenant_or_sub_fails_closed(self) -> None:
        with pytest.raises(AuthError, match="tenant"):
            auth_mod._principal_from_claims({"sub": "s"})
        with pytest.raises(AuthError, match="sub"):
            auth_mod._principal_from_claims({"tenant_id": "t"})


def test_fail_fast_raises_on_insecure_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth_mod.settings, "environment", "production")
    monkeypatch.setattr(auth_mod.settings, "auth_mode", "none")
    monkeypatch.setattr(auth_mod.settings, "require_auth", False)
    monkeypatch.setattr(auth_mod.settings, "cors_origins", ["https://a.example"])
    with pytest.raises(RuntimeError, match="Insecure production configuration"):
        auth_mod.fail_fast_if_insecure_production()


def test_principal_role_hierarchy() -> None:
    """Admin ⊃ editor ⊃ reader hierarchy."""
    reader = Principal(subject="s", tenant_id="t", roles=frozenset({Role.READER}))
    editor = Principal(subject="s", tenant_id="t", roles=frozenset({Role.EDITOR}))
    admin = Principal(subject="s", tenant_id="t", roles=frozenset({Role.ADMIN}))
    nobody = Principal(subject="s", tenant_id="t", roles=frozenset())

    assert reader.has_role(Role.READER)
    assert not reader.has_role(Role.EDITOR)
    assert editor.has_role(Role.READER)
    assert not editor.has_role(Role.ADMIN)
    assert admin.has_role(Role.READER) and admin.has_role(Role.ADMIN)
    assert not nobody.has_role(Role.READER)

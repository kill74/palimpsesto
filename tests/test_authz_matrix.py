"""WP1-C6: auth matrix parametrized over the OpenAPI route list.

Complements test_auth_oidc (token validation) and test_rbac (registry +
unit matrix) with end-to-end coverage:

- every non-infra OpenAPI operation is exercised with an insufficient
  principal (must be 403) and a sufficient one (authZ must pass) — proves
  the wiring on each route, not just the dependency logic
- 401/403 credential matrix across none | api_key | oidc modes
- cross-tenant isolation through the full stack: token tenant claim ->
  session scope -> response, including admin-of-another-tenant getting
  404 (not 204) on DELETE
- auth failures and RBAC denials never log tokens or API keys
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
import pytest_asyncio
import respx
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from palimpsesto.api import auth as auth_mod
from palimpsesto.api.auth import Role, reset_jwks_caches
from palimpsesto.api.main import app
from palimpsesto.api.rbac import required_role
from palimpsesto.db.models import Base
from palimpsesto.db.session import _principal_tenant, get_db

ISSUER = "https://idp.example.com"
AUDIENCE = "palimpsesto"
JWKS_URL = "https://idp.example.com/.well-known/jwks.json"
API_KEY = "correct-key"
READER_API_KEY = "reader-key"

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
INFRA_PATHS = {"/", "/health", "/ready", "/metrics"}  # unauthenticated infra probes

# All non-infra OpenAPI operations — the parametrization source for the
# per-route role matrix (registry coverage itself is asserted in test_rbac).
API_OPERATIONS = sorted(
    (method.upper(), path)
    for path, operations in app.openapi()["paths"].items()
    for method in operations
    if method in HTTP_METHODS
    and method.upper() not in ("HEAD", "OPTIONS")
    and path not in INFRA_PATHS
)

# Weakest token that must still be rejected (403) for each required role.
_WEAK_ROLES_FOR = {
    Role.READER: [],  # valid token with no roles at all
    Role.EDITOR: ["reader"],
    Role.ADMIN: ["editor"],
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def rsa_keypair() -> tuple[Any, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
    return private_key, {"keys": [jwk]}


@pytest.fixture
def oidc(monkeypatch: pytest.MonkeyPatch, rsa_keypair: tuple[Any, dict[str, Any]]):
    monkeypatch.setattr(auth_mod.settings, "auth_mode", "oidc")
    monkeypatch.setattr(auth_mod.settings, "oidc_issuer", ISSUER)
    monkeypatch.setattr(auth_mod.settings, "oidc_audience", AUDIENCE)
    monkeypatch.setattr(auth_mod.settings, "oidc_jwks_url", JWKS_URL)
    monkeypatch.setattr(auth_mod.settings, "oidc_jwks_cache_ttl", 600)
    monkeypatch.setattr(auth_mod.settings, "oidc_algorithms", ["RS256", "RS384", "RS512", "ES256"])
    reset_jwks_caches()
    yield rsa_keypair
    reset_jwks_caches()


@pytest_asyncio.fixture
async def api_client(oidc) -> AsyncGenerator[AsyncClient, None]:
    """Real app + real in-memory SQLite (session committed per request)."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        echo=False,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _db(request: Request) -> AsyncGenerator[AsyncSession, None]:
        # Same tenant resolution as the real get_db (request.state.principal),
        # so tenant scoping is exercised end to end.
        async with factory() as session:
            session.info["tenant_id"] = _principal_tenant(request)
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.clear()
    await engine.dispose()


# ---------------------------------------------------------------------------
# Token helpers
# ---------------------------------------------------------------------------


def mint(
    private_key: Any,
    *,
    roles: list[str] | None = None,
    tenant: str | None = "acme",
    algorithm: str = "RS256",
    kid: str | None = "k1",
    **overrides: Any,
) -> str:
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "sub": "user-1",
        "roles": roles if roles is not None else ["editor"],
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(hours=1),
    }
    if tenant is not None:
        claims["tenant_id"] = tenant
    claims.update(overrides)
    headers: dict[str, str] = {"kid": kid} if kid else {}
    key: Any = private_key
    if algorithm.startswith("HS"):
        key = b"0123456789abcdef0123456789abcdef"
    return jwt.encode(claims, key, algorithm=algorithm, headers=headers)


def _b64url(data: dict[str, Any]) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def alg_none_token() -> str:
    header = _b64url({"alg": "none", "kid": "k1"})
    payload = _b64url(
        {
            "sub": "user-1",
            "tenant_id": "acme",
            "roles": ["editor"],
            "iss": ISSUER,
            "aud": AUDIENCE,
            "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
        }
    )
    return f"{header}.{payload}."


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Per-route role matrix (parametrized over the OpenAPI route list)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path"), API_OPERATIONS)
async def test_every_openapi_route_rejects_weak_principal(
    oidc, api_client: AsyncClient, method: str, path: str
) -> None:
    """A principal below the required role gets 403 BEFORE validation."""
    private_key, jwks = oidc
    required = required_role(method, path)
    assert required is not None, f"{method} {path} missing from ENDPOINT_ROLES"

    url = (
        path.replace("{document_id}", "1")
        .replace("{version_id}", "1")
        .replace("{contradiction_id}", "1")
    )
    weak_roles = _WEAK_ROLES_FOR[required]

    with respx.mock(assert_all_mocked=False) as router:
        router.get(JWKS_URL).respond(200, json=jwks)
        response = await api_client.request(
            method,
            url,
            headers=bearer(mint(private_key, roles=weak_roles)),
            json={} if method in ("POST", "PATCH", "PUT") else None,
        )

    assert response.status_code == 403, (
        f"{method} {path}: weak principal got {response.status_code} "
        f"(expected 403): {response.text[:200]}"
    )


@pytest.mark.parametrize(("method", "path"), API_OPERATIONS)
async def test_every_openapi_route_passes_sufficient_principal(
    oidc, api_client: AsyncClient, method: str, path: str
) -> None:
    """An admin token passes authZ on every route.

    Status may be 4xx/5xx later — never 401/403.
    """
    private_key, jwks = oidc
    url = (
        path.replace("{document_id}", "1")
        .replace("{version_id}", "1")
        .replace("{contradiction_id}", "1")
    )

    with respx.mock(assert_all_mocked=False) as router:
        router.get(JWKS_URL).respond(200, json=jwks)
        response = await api_client.request(
            method,
            url,
            headers=bearer(mint(private_key, roles=["admin"])),
            json={} if method in ("POST", "PATCH", "PUT") else None,
        )

    assert response.status_code not in (401, 403), (
        f"{method} {path}: admin denied authZ with {response.status_code}: {response.text[:200]}"
    )


# ---------------------------------------------------------------------------
# 401/403 credential matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "credential", "expected_status"),
    [
        # none: everything passes as anonymous admin (dev/back-compat)
        ("none", "none", 200),
        ("none", "garbage_bearer", 200),
        # api_key: exact key or nothing
        ("api_key", "none", 401),
        ("api_key", "wrong_key", 401),
        ("api_key", "correct_header", 200),
        ("api_key", "correct_bearer", 200),
        # api_key reader tier: read-only key authenticates (GET needs reader)
        ("api_key", "reader_header", 200),
        ("api_key", "reader_bearer", 200),
        # oidc: valid signature+claims or nothing; 403 only when authZ fails
        ("oidc", "none", 401),
        ("oidc", "malformed", 401),
        ("oidc", "alg_none", 401),
        ("oidc", "hs256", 401),
        ("oidc", "expired", 401),
        ("oidc", "wrong_aud", 401),
        ("oidc", "wrong_iss", 401),
        ("oidc", "missing_tenant", 401),
        ("oidc", "no_roles", 403),
        ("oidc", "valid_editor", 200),
    ],
)
async def test_credential_matrix(
    oidc,
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    credential: str,
    expected_status: int,
) -> None:
    private_key, jwks = oidc

    if mode == "none":
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "none")
    elif mode == "api_key":
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "api_key")
        monkeypatch.setattr(auth_mod.settings, "api_key", API_KEY)
        monkeypatch.setattr(auth_mod.settings, "api_key_reader", READER_API_KEY)

    headers = _headers_for(private_key, credential)

    with respx.mock(assert_all_mocked=False, assert_all_called=False) as router:
        router.get(JWKS_URL).respond(200, json=jwks)
        response = await api_client.get("/documents", headers=headers)

    assert response.status_code == expected_status, response.text[:300]
    if expected_status == 401:
        # Generic detail only — never a reason an attacker could refine.
        assert response.json()["detail"] == "unauthorized"
        assert response.headers.get("www-authenticate") == "Bearer"


async def test_reader_key_cannot_write(
    oidc,
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reader-tier API key authenticates but is denied writes (403, not 401)."""
    monkeypatch.setattr(auth_mod.settings, "auth_mode", "api_key")
    monkeypatch.setattr(auth_mod.settings, "api_key", API_KEY)
    monkeypatch.setattr(auth_mod.settings, "api_key_reader", READER_API_KEY)

    read = await api_client.get("/documents", headers={"X-API-Key": READER_API_KEY})
    assert read.status_code == 200, read.text

    write = await api_client.post(
        "/documents",
        json={"title": "Nope", "source_uri": None},
        headers={"X-API-Key": READER_API_KEY},
    )
    assert write.status_code == 403, write.text


def _headers_for(private_key: Any, credential: str) -> dict[str, str]:
    if credential == "none":
        return {}
    if credential == "garbage_bearer":
        return bearer("not-a-jwt")
    if credential == "wrong_key":
        return {"X-API-Key": "wrong-key"}
    if credential == "correct_header":
        return {"X-API-Key": API_KEY}
    if credential == "correct_bearer":
        return bearer(API_KEY)
    if credential == "reader_header":
        return {"X-API-Key": READER_API_KEY}
    if credential == "reader_bearer":
        return bearer(READER_API_KEY)
    if credential == "malformed":
        return bearer("not-a-jwt")
    if credential == "alg_none":
        return bearer(alg_none_token())
    if credential == "hs256":
        return bearer(mint(private_key, algorithm="HS256"))
    if credential == "expired":
        return bearer(mint(private_key, exp=datetime.now(UTC) - timedelta(minutes=5)))
    if credential == "wrong_aud":
        return bearer(mint(private_key, aud="someone-else"))
    if credential == "wrong_iss":
        return bearer(mint(private_key, iss="https://evil.example.com"))
    if credential == "missing_tenant":
        return bearer(mint(private_key, tenant=None))
    if credential == "no_roles":
        return bearer(mint(private_key, roles=[]))
    if credential == "valid_editor":
        return bearer(mint(private_key, roles=["editor"]))
    raise AssertionError(f"unknown credential: {credential}")


# ---------------------------------------------------------------------------
# Cross-tenant isolation (full stack)
# ---------------------------------------------------------------------------


class TestCrossTenantIsolation:
    async def test_tenant_b_never_sees_tenant_a_data(self, oidc, api_client: AsyncClient) -> None:
        private_key, jwks = oidc
        token_a = bearer(mint(private_key, roles=["editor"], tenant="acme"))
        token_b = bearer(mint(private_key, roles=["admin"], tenant="other"))

        with respx.mock(assert_all_mocked=False) as router:
            router.get(JWKS_URL).respond(200, json=jwks)

            created = await api_client.post(
                "/documents",
                json={"title": "Regulamento de Férias", "source_uri": None},
                headers=token_a,
            )
            assert created.status_code == 200, created.text
            document_id = created.json()["id"]

            # Same tenant sees it.
            visible = await api_client.get(f"/documents/{document_id}", headers=token_a)
            assert visible.status_code == 200

            # Other tenant: not in the list, not fetchable, not deletable.
            listing = await api_client.get("/documents", headers=token_b)
            assert listing.status_code == 200
            assert listing.json() == []

            fetch = await api_client.get(f"/documents/{document_id}", headers=token_b)
            assert fetch.status_code == 404

            # Admin of ANOTHER tenant must not delete: scoping beats role.
            delete = await api_client.delete(f"/documents/{document_id}", headers=token_b)
            assert delete.status_code == 404

            # Original tenant still intact.
            still_there = await api_client.get(f"/documents/{document_id}", headers=token_a)
            assert still_there.status_code == 200


# ---------------------------------------------------------------------------
# Cross-tenant isolation parametrized over EVERY non-infra OpenAPI route
# ---------------------------------------------------------------------------

_TENANT_A_MARKER = "TENANT_A_SECRET_MARKER_9f3c"


@pytest.mark.parametrize(("method", "path"), API_OPERATIONS)
async def test_cross_tenant_isolation_per_route(
    oidc, api_client: AsyncClient, method: str, path: str
) -> None:
    """tenant-B ADMIN can neither read nor mutate tenant-A data — on EVERY route.

    Regardless of status code (404/403/422/200...), the tenant-A marker must
    never appear in the response, and tenant-A data must be untouched after.
    """
    private_key, jwks = oidc
    token_a = bearer(mint(private_key, roles=["editor"], tenant="acme"))
    token_b = bearer(mint(private_key, roles=["admin"], tenant="other"))

    with respx.mock(assert_all_mocked=False) as router:
        router.get(JWKS_URL).respond(200, json=jwks)

        created = await api_client.post(
            "/documents",
            json={"title": _TENANT_A_MARKER, "source_uri": None},
            headers=token_a,
        )
        assert created.status_code == 200, created.text
        a_id = created.json()["id"]

        url = (
            path.replace("{document_id}", str(a_id))
            .replace("{version_id}", "1")
            .replace("{contradiction_id}", "1")
        )
        response = await api_client.request(
            method,
            url,
            headers=token_b,
            json={} if method in ("POST", "PATCH", "PUT") else None,
        )

        # 1) no tenant-A data leaked in the response (status code is irrelevant)
        assert _TENANT_A_MARKER not in response.text, (
            f"{method} {path}: tenant-A data leaked to tenant-B (status {response.status_code})"
        )
        # 2) tenant-A data unchanged (no cross-tenant mutation), checked as tenant-A
        still = await api_client.get(f"/documents/{a_id}", headers=token_a)
        assert still.status_code == 200
        assert _TENANT_A_MARKER in still.text
        versions = await api_client.get(f"/documents/{a_id}/versions", headers=token_a)
        assert versions.status_code == 200


# ---------------------------------------------------------------------------
# Secret-free logging
# ---------------------------------------------------------------------------


class TestSecretFreeLogging:
    async def test_oidc_failure_never_logs_token(
        self,
        oidc,
        api_client: AsyncClient,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        private_key, jwks = oidc
        token = mint(private_key, exp=datetime.now(UTC) - timedelta(minutes=5))

        with respx.mock(assert_all_mocked=False) as router:
            router.get(JWKS_URL).respond(200, json=jwks)
            with caplog.at_level(logging.DEBUG):
                response = await api_client.get("/documents", headers=bearer(token))

        assert response.status_code == 401
        assert token not in caplog.text
        assert "oidc auth rejected" in caplog.text

    async def test_rbac_denial_never_logs_token(
        self,
        oidc,
        api_client: AsyncClient,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        private_key, jwks = oidc
        token = mint(private_key, roles=["reader"])

        with respx.mock(assert_all_mocked=False) as router:
            router.get(JWKS_URL).respond(200, json=jwks)
            with caplog.at_level(logging.DEBUG):
                response = await api_client.post(
                    "/documents",
                    json={"title": "X", "source_uri": None},
                    headers=bearer(token),
                )

        assert response.status_code == 403
        assert token not in caplog.text
        assert "rbac denied" in caplog.text

    async def test_api_key_failure_never_logs_key(
        self,
        oidc,
        api_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        wrong_key = "wrong-key-should-never-appear"
        monkeypatch.setattr(auth_mod.settings, "auth_mode", "api_key")
        monkeypatch.setattr(auth_mod.settings, "api_key", API_KEY)

        with caplog.at_level(logging.DEBUG):
            response = await api_client.get("/documents", headers={"X-API-Key": wrong_key})

        assert response.status_code == 401
        assert wrong_key not in caplog.text
        assert API_KEY not in caplog.text

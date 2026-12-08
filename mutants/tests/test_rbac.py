"""WP1: RBAC registry coverage + endpoint role enforcement (fail-closed).

- The registry must cover exactly the OpenAPI route list (no missing, no
  stale entries) so a new endpoint cannot ship without a role decision.
- Unit matrix: reader/editor/admin against representative endpoints, plus
  fail-closed behaviour for unregistered endpoints.
- E2E through the real app in oidc mode (respx-mocked JWKS): 401 without
  a token, 403 on role denial, success when the role is sufficient.
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
import pytest_asyncio
import respx
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from palimpsesto.api import auth as auth_mod
from palimpsesto.api.auth import Principal, Role, reset_jwks_caches
from palimpsesto.api.main import app
from palimpsesto.api.rbac import ENDPOINT_ROLES, enforce_endpoint_role, required_role
from palimpsesto.db.models import Base
from palimpsesto.db.session import _principal_tenant, get_db

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
# App-level routes, not behind the api_router (no auth dependency): health
# probes and the API landing page must stay reachable unauthenticated.
INFRA_PATHS = {"/", "/health", "/ready", "/metrics"}  # unauthenticated infra probes

ISSUER = "https://idp.example.com"
AUDIENCE = "palimpsesto"
JWKS_URL = "https://idp.example.com/.well-known/jwks.json"


# --------------------------------------------------------------------------
# Registry <-> OpenAPI coverage
# --------------------------------------------------------------------------


def _openapi_operations() -> set[tuple[str, str]]:
    schema = app.openapi()
    return {
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method in operations
        if method in HTTP_METHODS and method.upper() not in ("HEAD", "OPTIONS")
    }


def test_registry_covers_every_api_route() -> None:
    """Every non-infra OpenAPI operation must have an explicit role."""
    missing = sorted(
        f"{method} {path}"
        for method, path in _openapi_operations() - set(ENDPOINT_ROLES)
        if path not in INFRA_PATHS
    )
    assert not missing, "endpoints missing from ENDPOINT_ROLES: " + ", ".join(missing)


def test_registry_has_no_stale_entries() -> None:
    """No registry entry may point at a route that does not exist."""
    known = _openapi_operations()
    stale = sorted(f"{method} {path}" for method, path in set(ENDPOINT_ROLES) - known)
    assert not stale, "ENDPOINT_ROLES entries with no route: " + ", ".join(stale)


def test_infra_routes_are_not_enforced() -> None:
    """/, /health and /ready are intentionally outside the registry (infra probes)."""
    for path in INFRA_PATHS:
        assert required_role("GET", path) is None


def test_head_maps_to_get_role() -> None:
    assert required_role("HEAD", "/documents") == Role.READER


# --------------------------------------------------------------------------
# Unit matrix on enforce_endpoint_role
# --------------------------------------------------------------------------


def _principal(*roles: Role) -> Principal:
    return Principal(subject="user-1", tenant_id="acme", roles=frozenset(roles))


def _request(method: str, template: str | None) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": method,
        "path": template or "/unknown",
        "raw_path": (template or "/unknown").encode(),
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 1234),
        "server": ("test", 80),
        "scheme": "http",
    }
    if template is not None:
        scope["route"] = SimpleNamespace(path=template)
    return Request(scope)


async def _check(method: str, template: str, principal: Principal) -> None:
    await enforce_endpoint_role(_request(method, template), principal=principal)


class TestRoleMatrix:
    async def test_reader_can_read(self) -> None:
        await _check("GET", "/search", _principal(Role.READER))
        await _check("GET", "/documents", _principal(Role.READER))
        await _check("POST", "/ask", _principal(Role.READER))

    async def test_reader_cannot_write(self) -> None:
        for method, template in (
            ("POST", "/documents"),
            ("DELETE", "/documents/{document_id}"),
            ("PATCH", "/contradictions/{contradiction_id}"),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await _check(method, template, _principal(Role.READER))
            assert exc_info.value.status_code == 403

    async def test_editor_can_write_but_not_delete(self) -> None:
        await _check("POST", "/documents", _principal(Role.EDITOR))
        await _check("PATCH", "/contradictions/{contradiction_id}", _principal(Role.EDITOR))
        with pytest.raises(HTTPException) as exc_info:
            await _check("DELETE", "/documents/{document_id}", _principal(Role.EDITOR))
        assert exc_info.value.status_code == 403

    async def test_admin_can_do_everything_registered(self) -> None:
        admin = _principal(Role.ADMIN)
        for method, template in ENDPOINT_ROLES:
            await _check(method, template, admin)

    async def test_unregistered_endpoint_denied_even_for_admin(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            await enforce_endpoint_role(
                _request("GET", "/admin/backup"),
                principal=_principal(Role.ADMIN),
            )
        assert exc_info.value.status_code == 403

    async def test_missing_route_in_scope_denied(self) -> None:
        """No route object in scope = cannot verify = deny (fail-closed)."""
        with pytest.raises(HTTPException) as exc_info:
            await enforce_endpoint_role(
                _request("GET", None),
                principal=_principal(Role.ADMIN),
            )
        assert exc_info.value.status_code == 403


# --------------------------------------------------------------------------
# E2E through the real app (oidc mode, mocked JWKS, real SQLite session)
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def rsa_keypair() -> tuple[Any, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
    return private_key, {"keys": [jwk]}


def _mint(private_key: Any, roles: list[str], **overrides: Any) -> str:
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "sub": "user-1",
        "tenant_id": "acme",
        "roles": roles,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(hours=1),
    }
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "k1"})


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
async def client(oidc) -> AsyncGenerator[AsyncClient, None]:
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


class TestRbacEndToEnd:
    async def test_no_token_is_401(self, client: AsyncClient) -> None:
        with respx.mock(assert_all_mocked=False):
            response = await client.get("/documents")
        assert response.status_code == 401

    async def test_reader_get_is_allowed(self, oidc, client: AsyncClient) -> None:
        private_key, jwks = oidc
        with respx.mock(assert_all_mocked=False) as router:
            router.get(JWKS_URL).respond(200, json=jwks)
            response = await client.get(
                "/documents",
                headers={"Authorization": f"Bearer {_mint(private_key, ['reader'])}"},
            )
        assert response.status_code == 200, response.text
        assert response.json() == []

    async def test_reader_post_is_403(self, oidc, client: AsyncClient) -> None:
        private_key, jwks = oidc
        with respx.mock(assert_all_mocked=False) as router:
            router.get(JWKS_URL).respond(200, json=jwks)
            response = await client.post(
                "/documents",
                json={"title": "Regulamento", "source_uri": None},
                headers={"Authorization": f"Bearer {_mint(private_key, ['reader'])}"},
            )
        assert response.status_code == 403
        assert response.json()["detail"] == "forbidden"

    async def test_editor_post_then_admin_delete(self, oidc, client: AsyncClient) -> None:
        private_key, jwks = oidc
        editor = {"Authorization": f"Bearer {_mint(private_key, ['editor'])}"}
        admin = {"Authorization": f"Bearer {_mint(private_key, ['admin'])}"}
        reader = {"Authorization": f"Bearer {_mint(private_key, ['reader'])}"}

        with respx.mock(assert_all_mocked=False) as router:
            router.get(JWKS_URL).respond(200, json=jwks)

            created = await client.post(
                "/documents",
                json={"title": "Regulamento de Férias", "source_uri": None},
                headers=editor,
            )
            assert created.status_code == 200, created.text
            document_id = created.json()["id"]

            # editor cannot delete (admin-only)
            denied = await client.delete(f"/documents/{document_id}", headers=editor)
            assert denied.status_code == 403

            # reader cannot delete either
            denied_reader = await client.delete(f"/documents/{document_id}", headers=reader)
            assert denied_reader.status_code == 403

            deleted = await client.delete(f"/documents/{document_id}", headers=admin)
            assert deleted.status_code == 204

    async def test_unknown_role_claim_is_not_granted(self, oidc, client: AsyncClient) -> None:
        """A token claiming 'superuser' gets no role -> reader ops denied."""
        private_key, jwks = oidc
        with respx.mock(assert_all_mocked=False) as router:
            router.get(JWKS_URL).respond(200, json=jwks)
            response = await client.post(
                "/documents",
                json={"title": "X", "source_uri": None},
                headers={"Authorization": f"Bearer {_mint(private_key, ['superuser'])}"},
            )
        assert response.status_code == 403

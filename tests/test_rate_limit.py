"""WP2.2 in-memory rate limiting: sliding window, 429 + Retry-After, two tiers."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from palimpsesto.api.ratelimit import RateLimiter, RateLimitMiddleware
from palimpsesto.config import settings

# --- RateLimiter unit -----------------------------------------------------------

def test_within_limit_then_exceeded() -> None:
    rl = RateLimiter(max_requests=2, window_seconds=60)
    assert rl.check("k", now=100.0) is True
    assert rl.check("k", now=101.0) is True
    assert rl.check("k", now=102.0) is False  # 3rd within window


def test_window_slides_allows_again() -> None:
    rl = RateLimiter(max_requests=1, window_seconds=10)
    assert rl.check("k", now=100.0) is True
    assert rl.check("k", now=105.0) is False
    assert rl.check("k", now=111.0) is True  # oldest hit expired


def test_retry_after_at_least_one_and_reset() -> None:
    rl = RateLimiter(max_requests=1, window_seconds=10)
    assert rl.check("k", now=100.0) is True
    assert rl.retry_after("k", now=100.0) >= 1
    rl.reset()
    assert rl.check("k", now=100.0) is True


def test_keys_are_independent() -> None:
    rl = RateLimiter(max_requests=1, window_seconds=60)
    assert rl.check("a", now=1.0) is True
    assert rl.check("b", now=1.0) is True  # different client


# --- middleware ----------------------------------------------------------------

def _app(monkeypatch: pytest.MonkeyPatch, *, req: int, auth: int) -> FastAPI:
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_requests", req)
    monkeypatch.setattr(settings, "rate_limit_auth_requests", auth)
    monkeypatch.setattr(settings, "rate_limit_window_seconds", 60)
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"ok": "1"}

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"ok": "1"}

    return app


def test_429_and_retry_after_when_limit_exceeded(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(monkeypatch, req=2, auth=999))
    # authenticated tier (general): two ok, third 429 + Retry-After
    h = {"Authorization": "Bearer x"}
    assert client.get("/ping", headers=h).status_code == 200
    assert client.get("/ping", headers=h).status_code == 200
    r = client.get("/ping", headers=h)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) >= 1


def test_unauthenticated_stricter_auth_tier(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(monkeypatch, req=999, auth=1))
    assert client.get("/ping").status_code == 200  # no credentials -> auth tier
    r = client.get("/ping")
    assert r.status_code == 429  # auth tier limit (1) hit


def test_infra_routes_exempt(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(monkeypatch, req=1, auth=1))
    for _ in range(5):
        assert client.get("/health").status_code == 200  # /health never rate-limited


def test_disabled_is_passthrough(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _app(monkeypatch, req=1, auth=1)
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    client = TestClient(app)
    for _ in range(5):
        assert client.get("/ping", headers={"Authorization": "x"}).status_code == 200


def test_idle_keys_are_evicted() -> None:
    """Regression: a key with no in-window hits is removed (bounded memory)."""
    from palimpsesto.api.ratelimit import RateLimiter

    limiter = RateLimiter(max_requests=5, window_seconds=60)
    assert limiter.check("ip-1", now=100.0)
    limiter.retry_after("ip-1", now=100.0 + 61.0)  # prune everything, no re-add
    assert "ip-1" not in limiter._hits

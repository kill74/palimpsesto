"""WP2.2 in-memory rate limiting: sliding window, 429 + Retry-After, two tiers."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from palimpsesto.api.ratelimit import RateLimiter, RateLimitMiddleware
from palimpsesto.config import settings
from tests.conftest import skip_or_fail_db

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


def test_exhausted_reports_full_window_without_recording() -> None:
    rl = RateLimiter(max_requests=1, window_seconds=60)
    assert rl.exhausted("k", now=100.0) == (False, 0)
    assert rl.check("k", now=100.0) is True
    exhausted, retry = rl.exhausted("k", now=101.0)
    assert exhausted is True
    assert retry >= 1
    # Peeking recorded nothing: after the window the key is admitted.
    assert rl.check("k", now=161.0) is True


def test_idle_keys_are_evicted() -> None:
    """Regression: a key with no in-window hits is removed (bounded memory)."""
    from palimpsesto.api.ratelimit import RateLimiter

    limiter = RateLimiter(max_requests=5, window_seconds=60)
    assert limiter.check("ip-1", now=100.0)
    limiter.retry_after("ip-1", now=100.0 + 61.0)  # prune everything, no re-add
    assert "ip-1" not in limiter._hits


def test_key_rotation_sweep_is_incremental_and_evicts_idle_keys() -> None:
    """Past 1024 keys, idle buckets drain gradually over later checks.

    The sweep must neither spike on one request (bounded slice per
    check) nor leak: after the window passes, repeated checks evict
    every stale key.
    """
    limiter = RateLimiter(max_requests=5, window_seconds=60)
    for i in range(1100):
        assert limiter.check(f"ip-{i}", now=100.0)
    # Within the window nothing expires, so all keys survive the fill
    # (sweep cycles run but prune nothing live).
    assert len(limiter._hits) >= 1024
    # Advance past the window; each check prunes one bounded slice.
    for _ in range(40):
        limiter.check("fresh", now=200.0)
        limiter._hits.pop("fresh", None)  # keep only the sweep effect
    assert not [k for k in limiter._hits if k.startswith("ip-")]


# --- shared store abstraction --------------------------------------------------


@pytest.mark.asyncio
async def test_in_memory_store_check_and_retry() -> None:
    from palimpsesto.api.ratelimit import InMemoryStore

    store = InMemoryStore(max_requests=1, window_seconds=10)
    allowed, _ = await store.check("k")
    assert allowed is True
    allowed, retry = await store.check("k")
    assert allowed is False and retry >= 1
    await store.reset()
    allowed, _ = await store.check("k")
    assert allowed is True


@pytest.mark.asyncio
async def test_middleware_uses_shared_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """The middleware must await the shared store, not a per-process dict."""
    from palimpsesto.api.ratelimit import RateLimitMiddleware

    class _RecordingStore:
        def __init__(self) -> None:
            self.calls = 0

        async def check(self, key: str) -> tuple[bool, int]:
            self.calls += 1
            return (self.calls == 1, 3)

        async def reset(self) -> None:
            return None

    recorded = _RecordingStore()

    def _factory() -> tuple[_RecordingStore, _RecordingStore]:
        return recorded, recorded

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(
        RateLimitMiddleware, "_store_factory", staticmethod(_factory), raising=False
    )
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"ok": "1"}

    client = TestClient(app)
    assert client.get("/ping").status_code == 200
    second = client.get("/ping")
    assert second.status_code == 429
    assert second.headers["Retry-After"] == "3"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_redis_store_against_real_server() -> None:
    """Real Redis (docker) integration; skipped when unavailable."""
    redis = pytest.importorskip("redis.asyncio")

    from palimpsesto.api.ratelimit import RedisStore

    url = "redis://localhost:6379/9"
    try:
        client = redis.from_url(url, decode_responses=True)
        await client.ping()
    except Exception as exc:  # noqa: BLE001
        skip_or_fail_db(f"no redis at {url}: {exc}")
    store = RedisStore(url=url, max_requests=2, window_seconds=30)
    await store.reset()
    assert (await store.check("ip"))[0] is True
    assert (await store.check("ip"))[0] is True
    allowed, retry = await store.check("ip")
    assert allowed is False and retry >= 1
    await store.reset()

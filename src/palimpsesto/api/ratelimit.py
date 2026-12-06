"""In-memory per-client rate limiting (WP2.2).

No external store: a per-process sliding-window limiter. Production with
multiple workers should use a shared store (Redis); documented. Two
tiers keyed by client IP:

- general: `PALIMPSESTO_RATE_LIMIT_REQUESTS` per `..._WINDOW_SECONDS`;
- stricter ("auth"): `PALIMPSESTO_RATE_LIMIT_AUTH_REQUESTS` per window
  for unauthenticated requests (no `Authorization`/`X-API-Key` header).

Infra routes `/` and `/health` are exempt. Exceeded -> 429 + `Retry-After`.
Config-gated `PALIMPSESTO_RATE_LIMIT_ENABLED` (default false;
production profile sets true).
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Protocol
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.types import ASGIApp

from palimpsesto.config import settings

EXEMPT_PATHS = frozenset({"/", "/health"})


class RateLimiter:
    """Sliding-window in-memory rate limiter (per key)."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        """Set the per-window request limit and window length in seconds."""
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> None:
        """Drop hits older than the sliding window; evict empty buckets.

        Evicting idle keys bounds memory: without it `_hits` grows for every
        distinct client key ever seen.
        """
        bucket = self._hits.get(key)
        if bucket is None:
            return
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            del self._hits[key]

    def check(self, key: str, now: float | None = None) -> bool:
        """Record a hit; return True if within limit, False if exceeded."""
        now = time.monotonic() if now is None else now
        self._prune(key, now)
        bucket = self._hits.setdefault(key, deque())
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Seconds until the oldest in-window hit expires (>= 1)."""
        now = time.monotonic() if now is None else now
        self._prune(key, now)
        bucket = self._hits.get(key)
        if not bucket:
            return 1
        return max(1, int(self.window_seconds - (now - bucket[0])) + 1)

    def reset(self) -> None:
        """Clear all recorded hits."""
        self._hits.clear()


class RateLimitStore(Protocol):
    """Shared rate-limit store (async so a Redis backend fits)."""

    async def check(self, key: str) -> tuple[bool, int]:
        """Record a hit for `key`; return (allowed, retry_after_seconds)."""
        ...

    async def reset(self) -> None:
        """Clear the store (tests/ops)."""
        ...


class InMemoryStore:
    """Per-process store backed by `RateLimiter` (default)."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        """Wrap a sliding-window limiter."""
        self._limiter = RateLimiter(max_requests, window_seconds)

    async def check(self, key: str) -> tuple[bool, int]:
        """Record a hit using the monotonic clock."""
        now = time.monotonic()
        allowed = self._limiter.check(key, now)
        return allowed, 0 if allowed else self._limiter.retry_after(key, now)

    async def reset(self) -> None:
        """Clear all keys."""
        self._limiter.reset()


# Atomic sliding window: prune, count, admit or return retry_after.
_REDIS_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry = 1
  if oldest[2] then retry = math.max(1, math.floor(tonumber(oldest[2]) + window - now) + 1) end
  return {0, retry}
end
redis.call('ZADD', key, now, member)
redis.call('EXPIRE', key, window)
return {1, 0}
"""


class RedisStore:
    """Shared sliding-window store over Redis (multi-worker deployments).

    Requires the optional `redis` package (`pip install -e ".[ratelimit]"`).
    Uses a server-side wall clock so all workers share one time base.
    """

    def __init__(self, *, url: str, max_requests: int, window_seconds: int) -> None:
        """Configure the Redis URL and window; connects lazily."""
        self.url = url
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._client: object | None = None

    def _client_or_raise(self) -> object:
        if self._client is None:
            try:
                import redis.asyncio as redis
            except ImportError as exc:  # pragma: no cover - needs optional extra
                raise RuntimeError(
                    'redis package required for PALIMPSESTO_RATE_LIMIT_REDIS_URL '
                    '(pip install -e ".[ratelimit]")'
                ) from exc
            self._client = redis.from_url(self.url, decode_responses=True)
        return self._client

    async def check(self, key: str) -> tuple[bool, int]:
        """Atomically record a hit in a per-key sorted set."""
        client = self._client_or_raise()
        redis_key = f"palimpsesto:ratelimit:{key}"
        allowed, retry = await client.eval(  # type: ignore[attr-defined]
            _REDIS_LUA,
            1,
            redis_key,
            time.time(),
            self.window_seconds,
            self.max_requests,
            f"{time.time()}:{uuid4().hex}",
        )
        return bool(int(allowed)), int(retry)

    async def reset(self) -> None:
        """Delete all rate-limit keys (test/ops helper)."""
        client = self._client_or_raise()
        keys = [k async for k in client.scan_iter(match="palimpsesto:ratelimit:*")]  # type: ignore[attr-defined]
        if keys:
            await client.delete(*keys)  # type: ignore[attr-defined]


def _is_unauthenticated(request: Request) -> bool:
    """No credential header present (stricter 'auth' tier keying)."""
    return not (request.headers.get("authorization") or request.headers.get("x-api-key"))


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Apply rate limiting; 429 + Retry-After when exceeded."""

    def __init__(self, app: ASGIApp) -> None:
        """Build the general and stricter auth-tier stores from settings.

        A shared Redis store is used only when `PALIMPSESTO_RATE_LIMIT_REDIS_URL`
        is set (multi-worker); otherwise per-process in-memory stores.
        """
        super().__init__(app)
        general, auth = self._store_factory()
        self._general = general
        self._auth = auth

    @staticmethod
    def _store_factory() -> tuple[RateLimitStore, RateLimitStore]:
        """Build (general, auth-tier) stores from settings."""
        if settings.rate_limit_redis_url:
            return (
                RedisStore(
                    url=settings.rate_limit_redis_url,
                    max_requests=settings.rate_limit_requests,
                    window_seconds=settings.rate_limit_window_seconds,
                ),
                RedisStore(
                    url=settings.rate_limit_redis_url,
                    max_requests=settings.rate_limit_auth_requests,
                    window_seconds=settings.rate_limit_window_seconds,
                ),
            )
        return (
            InMemoryStore(settings.rate_limit_requests, settings.rate_limit_window_seconds),
            InMemoryStore(settings.rate_limit_auth_requests, settings.rate_limit_window_seconds),
        )

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Rate-limit the request; 429 + Retry-After when exceeded."""
        if not settings.rate_limit_enabled or request.url.path in EXEMPT_PATHS:
            return await call_next(request)

        key = request.client.host if request.client else "unknown"
        store = self._auth if _is_unauthenticated(request) else self._general
        allowed, retry_after = await store.check(key)
        if not allowed:
            return PlainTextResponse(
                "Too Many Requests",
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)

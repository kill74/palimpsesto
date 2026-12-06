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


def _is_unauthenticated(request: Request) -> bool:
    """No credential header present (stricter 'auth' tier keying)."""
    return not (request.headers.get("authorization") or request.headers.get("x-api-key"))


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Apply rate limiting; 429 + Retry-After when exceeded."""

    def __init__(self, app: ASGIApp) -> None:
        """Build the general and stricter auth-tier limiters from settings."""
        super().__init__(app)
        self._general = RateLimiter(
            settings.rate_limit_requests, settings.rate_limit_window_seconds
        )
        self._auth = RateLimiter(
            settings.rate_limit_auth_requests, settings.rate_limit_window_seconds
        )

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Rate-limit the request; 429 + Retry-After when exceeded."""
        if not settings.rate_limit_enabled or request.url.path in EXEMPT_PATHS:
            return await call_next(request)

        key = request.client.host if request.client else "unknown"
        limiter = self._auth if _is_unauthenticated(request) else self._general
        if not limiter.check(key):
            return PlainTextResponse(
                "Too Many Requests",
                status_code=429,
                headers={"Retry-After": str(limiter.retry_after(key))},
            )
        return await call_next(request)

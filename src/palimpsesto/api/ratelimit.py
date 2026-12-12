"""Per-client sliding-window rate limiting (two tiers, 429 on excess).

Keying and tiers:

- The bucket key is the client IP (``request.client.host``, with a shared
  ``unknown`` bucket when the transport provides no peer). It is *not*
  the principal, tenant, or path: limiting is per network client, so a
  shared NAT address shares one budget, and one client probing many
  endpoints shares one budget across endpoints.
- General tier: ``PALIMPSESTO_RATE_LIMIT_REQUESTS`` hits per
  ``PALIMPSESTO_RATE_LIMIT_WINDOW_SECONDS`` for requests carrying a
  credential header.
- Auth tier (stricter): ``PALIMPSESTO_RATE_LIMIT_AUTH_REQUESTS`` per
  window for requests with *no* ``Authorization`` and *no* ``X-API-Key``
  header. Tier selection looks only at header *presence* -- rate
  limiting runs before authentication and never validates the
  credential -- so a present-but-invalid header lands in the general
  tier and is then rejected by authN with 401. To stop credential
  guessing through that seam, every 401 response is ALSO recorded
  against the auth-tier budget, and a client whose auth budget is
  exhausted is rejected with 429 before anything else runs.

Backends: by default each process keeps its own in-memory sliding
window, which means the effective limit multiplies with the worker
count. Setting ``PALIMPSESTO_RATE_LIMIT_REDIS_URL`` switches both tiers
to a shared Redis sorted-set store whose prune/count/admit step is a
single atomic Lua script, making the limit exact across workers.

Gating and exemptions: the middleware passes requests through uncounted
while ``PALIMPSESTO_RATE_LIMIT_ENABLED`` is false (default). The infra
routes ``/``, ``/health``, and ``/ready`` are always exempt, so probes
keep working during an attack or an outage. Exceeding a tier returns
``429`` with a ``Retry-After`` header (seconds until the oldest
in-window hit expires); rejected hits are not recorded, so hammering
does not extend its own penalty window.

Implementation: pure ASGI (no ``BaseHTTPMiddleware``). Measured
in-process with an identical FastAPI app over httpx ASGITransport,
the Starlette wrapper cost ~40-50% throughput (~3700-4900 rps vs
~8000 rps without middleware, flat across concurrency); this
callable forwards ASGI messages untouched on admit paths, so only
the store decision itself costs anything.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from typing import Any, Protocol
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from palimpsesto.config import settings

logger = logging.getLogger(__name__)

# Exact path matches only (no prefixes): a future ``/healthz`` route
# would be limited unless added here deliberately.
EXEMPT_PATHS = frozenset({"/", "/health", "/ready"})


class RateLimiter:
    """Sliding-window limiter over per-key hit timestamps.

    Not internally locked: callers in this codebase invoke it from a
    single event loop (``InMemoryStore.check`` performs no await between
    prune/count/admit), so the sequence is atomic per process. Do not
    share one limiter across threads without external synchronization.
    """

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        """Initialize the window budget for every key.

        Args:
            max_requests: Hits admitted per key per window. A key at
                exactly this many in-window hits is rejected.
            window_seconds: Sliding window length in seconds; a hit
                stops counting once its age reaches this.
        """
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._last_full_prune: float | None = None
        self._sweep_keys: list[str] | None = None
        self._sweep_pos = 0

    def _prune(self, key: str, now: float) -> None:
        """Drop expired hits for ``key`` and evict its bucket if empty.

        Args:
            key: Bucket to prune.
            now: Current monotonic timestamp (same clock as ``check``).

        Evicting empty buckets bounds memory: without it ``_hits`` grows
        for every distinct client key ever seen, including one-shot
        scanners.
        """
        bucket = self._hits.get(key)
        if bucket is None:
            return
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            del self._hits[key]

    # Keys evicted per sweep step: enough to outpace one new key per
    # request under rotation, small enough that no request pays an
    # O(total-keys) spike.
    _PRUNE_BUDGET = 64

    def _prune_some(self, now: float) -> None:
        """Evict idle buckets incrementally, a bounded slice per call.

        A sweep cycle snapshots the current keys once, then each call
        prunes the next ``_PRUNE_BUDGET`` of them; keys inserted
        mid-cycle wait for the next cycle (started after the window
        throttle, see ``check``). Keys that never return are therefore
        still reclaimed under rotation, but the cost spreads over
        requests instead of landing as one full-dict sweep on a
        single unlucky request.

        Args:
            now: Current monotonic timestamp.
        """
        if self._sweep_keys is None:
            self._sweep_keys = list(self._hits)
            self._sweep_pos = 0
            self._last_full_prune = now
        keys = self._sweep_keys
        end = min(self._sweep_pos + self._PRUNE_BUDGET, len(keys))
        for stale in keys[self._sweep_pos : end]:
            self._prune(stale, now)
        self._sweep_pos = end
        if self._sweep_pos >= len(keys):
            self._sweep_keys = None
            self._sweep_pos = 0

    def check(self, key: str, now: float | None = None) -> bool:
        """Record one hit for ``key`` if the window still has budget.

        Args:
            key: Bucket key (client IP in the middleware).
            now: Monotonic timestamp; injectable for tests. Defaults
                to ``time.monotonic()``.

        Returns:
            True and records the hit when fewer than ``max_requests``
            hits are in-window; False -- recording nothing -- when the
            budget is exhausted. Not recording rejections is what lets
            ``retry_after`` be computed from the oldest admitted hit.
        """
        now = time.monotonic() if now is None else now
        # Bound memory under key rotation: once many distinct keys are
        # held, sweep idle buckets incrementally — start a cycle at
        # most once per window, then advance it on every check while
        # it runs.
        if self._sweep_keys is not None or (
            len(self._hits) >= 1024
            and (
                self._last_full_prune is None or now - self._last_full_prune >= self.window_seconds
            )
        ):
            self._prune_some(now)
        self._prune(key, now)
        bucket = self._hits.setdefault(key, deque())
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Compute seconds until ``key`` may be admitted again.

        Args:
            key: Bucket key to inspect (expired hits are pruned first).
            now: Monotonic timestamp; defaults to ``time.monotonic()``.

        Returns:
            Seconds until the oldest in-window hit ages out, rounded
            up and clamped to at least 1; also 1 when the bucket is
            empty (no penalty to wait out).
        """
        now = time.monotonic() if now is None else now
        self._prune(key, now)
        bucket = self._hits.get(key)
        if not bucket:
            return 1
        return max(1, int(self.window_seconds - (now - bucket[0])) + 1)

    def exhausted(self, key: str, now: float | None = None) -> tuple[bool, int]:
        """Report whether ``key`` is at budget WITHOUT recording a hit.

        Args:
            key: Bucket key (client IP in the middleware).
            now: Monotonic timestamp; injectable for tests.

        Returns:
            ``(True, retry_after)`` when the window is full, else
            ``(False, 0)``. Used for the auth-failure pre-check, where
            recording on every request would punish legitimate callers.
        """
        now = time.monotonic() if now is None else now
        self._prune(key, now)
        bucket = self._hits.get(key)
        if bucket and len(bucket) >= self.max_requests:
            return True, self.retry_after(key, now)
        return False, 0

    def reset(self) -> None:
        """Clear every recorded hit bucket (tests/ops helper)."""
        self._hits.clear()


class RateLimitStore(Protocol):
    """Async store interface shared by the in-memory and Redis backends.

    Async so the Redis backend fits without blocking the event loop;
    the in-memory backend performs no I/O. Implementations must make
    prune/count/admit atomic per key -- the middleware has no other
    synchronization.
    """

    async def check(self, key: str) -> tuple[bool, int]:
        """Record a hit for ``key`` and report the admission decision.

        Args:
            key: Bucket key (client IP in the middleware).

        Returns:
            ``(True, 0)`` when the hit was admitted and recorded, or
            ``(False, retry_after_seconds)`` with a positive wait when
            the window is full. Rejected hits must not be recorded.
        """
        ...

    async def reset(self) -> None:
        """Clear all recorded hits across every key (tests/ops)."""
        ...

    async def peek(self, key: str) -> tuple[bool, int]:
        """Report admission for ``key`` WITHOUT recording a hit.

        Args:
            key: Bucket key (client IP in the middleware).

        Returns:
            ``(False, retry_after)`` when at budget, else ``(True, 0)``
            -- the same ``(allowed, retry_after)`` shape as ``check``.
            Optional capability: stores written before this method
            existed may omit it; callers must getattr-guard.
        """
        ...


class InMemoryStore:
    """Per-process store backed by ``RateLimiter`` (the default backend).

    Budgets are per worker process: with ``N`` uvicorn workers the
    effective limit is ``N`` times the configured one. Correct for
    single-process deployments and tests; use ``RedisStore`` for
    multi-worker exactness.
    """

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        """Wrap a sliding-window limiter.

        Args:
            max_requests: Hits admitted per key per window.
            window_seconds: Sliding window length in seconds.
        """
        self._limiter = RateLimiter(max_requests, window_seconds)

    async def check(self, key: str) -> tuple[bool, int]:
        """Record a hit on the monotonic clock.

        Args:
            key: Bucket key (client IP in the middleware).

        Returns:
            ``(allowed, retry_after_seconds)``; the retry value is 0
            exactly when the hit was admitted, and is sampled with the
            same ``now`` as the admission check so the pair is coherent.
        """
        now = time.monotonic()
        allowed = self._limiter.check(key, now)
        return allowed, 0 if allowed else self._limiter.retry_after(key, now)

    async def peek(self, key: str) -> tuple[bool, int]:
        """Report exhaustion without recording (see ``RateLimiter.exhausted``)."""
        exhausted, retry_after = self._limiter.exhausted(key)
        return (not exhausted), (0 if not exhausted else retry_after)

    async def reset(self) -> None:
        """Clear all recorded hits in this process only."""
        self._limiter.reset()


# Count-only variant: prune + count, never admit/record.
_REDIS_PEEK_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry = 1
  if oldest[2] then retry = math.max(1, math.floor(tonumber(oldest[2]) + window - now) + 1) end
  return {0, retry}
end
return {1, 0}
"""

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

    Requires the optional ``redis`` package (``pip install -e ".[ratelimit]"``).
    Each hit is one member of a per-key sorted set scored by timestamp;
    prune, count, and admit run as a single atomic Lua script so the
    limit stays exact under concurrency. Scores use the *application*
    wall clock (``time.time()`` passed into the script), so workers must
    have synchronized clocks for cross-worker fairness.
    """

    def __init__(
        self,
        *,
        url: str,
        max_requests: int,
        window_seconds: int,
        key_prefix: str = "palimpsesto:ratelimit",
    ) -> None:
        """Initialize the store without connecting (lazy client creation).

        Args:
            url: Redis connection URL (``PALIMPSESTO_RATE_LIMIT_REDIS_URL``).
            max_requests: Hits admitted per key per window.
            window_seconds: Sliding window length in seconds; also the
                sorted-set key TTL refreshed on each admitted hit.
            key_prefix: Redis key namespace for this store. The two
                middleware tiers MUST use distinct prefixes: sharing
                one keyspace made authenticated and unauthenticated
                hits consume a single budget and interfere.

        Note:
            The missing-extra ``RuntimeError`` surfaces later, on first
            use (see ``_client_or_raise``), not here. Deferring it keeps
            import/startup usable in environments that never enable the
            Redis backend.
        """
        self.url = url
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.key_prefix = key_prefix
        self._client: Any = None

    def _client_or_raise(self) -> Any:
        """Return the cached Redis client, creating it on first use.

        Returns:
            A ``redis.asyncio`` client with decoded responses, reused
            for the store's lifetime.

        Raises:
            RuntimeError: If the optional ``redis`` package is not
                installed, with install instructions for the extra.
        """
        if self._client is None:
            try:
                import redis.asyncio as redis
            except ImportError as exc:  # pragma: no cover - needs optional extra
                raise RuntimeError(
                    "redis package required for PALIMPSESTO_RATE_LIMIT_REDIS_URL "
                    '(pip install -e ".[ratelimit]")'
                ) from exc
            # Bounded waits: a blackholed Redis must fail (and fail open in
            # dispatch) quickly instead of hanging every request forever.
            self._client = redis.from_url(
                self.url,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
        return self._client

    async def check(self, key: str) -> tuple[bool, int]:
        """Atomically record a hit in the per-key sorted set (Lua script).

        Args:
            key: Bucket key; stored under ``<key_prefix>:<key>``.

        Returns:
            ``(allowed, retry_after_seconds)`` from the script; the
            member name embeds a UUID so concurrent hits at the same
            timestamp never collide in the sorted set. Raises
            ``RuntimeError`` (via ``_client_or_raise``) when the
            optional ``redis`` package is missing.
        """
        client = self._client_or_raise()
        redis_key = f"{self.key_prefix}:{key}"
        allowed, retry = await client.eval(
            _REDIS_LUA,
            1,
            redis_key,
            time.time(),
            self.window_seconds,
            self.max_requests,
            f"{time.time()}:{uuid4().hex}",
        )
        return bool(int(allowed)), int(retry)

    async def peek(self, key: str) -> tuple[bool, int]:
        """Report admission without recording (count-only Lua script)."""
        client = self._client_or_raise()
        redis_key = f"{self.key_prefix}:{key}"
        allowed, retry = await client.eval(
            _REDIS_PEEK_LUA,
            1,
            redis_key,
            time.time(),
            self.window_seconds,
            self.max_requests,
        )
        return bool(int(allowed)), int(retry)

    async def reset(self) -> None:
        """Delete every ``<key_prefix>:*`` key (tests/ops helper).

        Raises ``RuntimeError`` (via ``_client_or_raise``) when the
        optional ``redis`` package is missing.
        """
        client = self._client_or_raise()
        keys = [k async for k in client.scan_iter(match=f"{self.key_prefix}:*")]
        if keys:
            await client.delete(*keys)


def _is_unauthenticated(scope: Scope) -> bool:
    """Select the stricter auth tier when no credential header is present.

    Args:
        scope: ASGI connection scope. Only header *presence* with a
            non-empty value counts (the previous Starlette
            ``Request.headers`` truthiness semantics), because rate
            limiting runs before authentication and never validates
            the credential: a present-but-invalid credential selects
            the general tier and fails later with 401.

    Returns:
        True when neither `Authorization` nor `X-API-Key` carries a
        value.
    """
    for name, value in scope.get("headers", []):
        if value and name.lower() in (b"authorization", b"x-api-key"):
            return False
    return True


async def _send_too_many(send: Send, retry_after: int) -> None:
    """Emit the shared plain-text 429 exhaustion response.

    Args:
        send: Client send callable.
        retry_after: Seconds until the client's oldest in-window hit
            expires, mirrored into the `Retry-After` header.
    """
    body = b"Too Many Requests"
    await send(
        {
            "type": "http.response.start",
            "status": 429,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode("latin-1")),
                (b"retry-after", str(retry_after).encode("latin-1")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class RateLimitMiddleware:
    """Reject over-budget clients with 429 before routing/authN run.

    The two tiers are independent budgets keyed by client IP (see the
    module docstring): unauthenticated requests draw from the stricter
    auth tier, credentialed ones from the general tier. Pure ASGI:
    admit paths forward scope/receive/send untouched, so nothing is
    allocated per request beyond the store decision itself.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Build the general and auth-tier stores from settings.

        Args:
            app: Downstream ASGI application.

        A shared Redis store pair is used only when
        ``PALIMPSESTO_RATE_LIMIT_REDIS_URL`` is set (multi-worker);
        otherwise two per-process in-memory stores are created. Limits
        and window are snapshotted from settings at construction, so
        changing settings afterwards requires rebuilding the middleware.
        """
        self.app = app
        general, auth = self._store_factory()
        self._general = general
        self._auth = auth

    @staticmethod
    def _store_factory() -> tuple[RateLimitStore, RateLimitStore]:
        """Build the ``(general, auth-tier)`` store pair from settings.

        Returns:
            One store per tier; both share the configured window
            length and differ only in budget (auth tier uses the
            stricter ``rate_limit_auth_requests`` limit). The backend
            (Redis vs in-memory) is the same for both tiers.
        """
        if settings.rate_limit_redis_url:
            return (
                RedisStore(
                    url=settings.rate_limit_redis_url,
                    max_requests=settings.rate_limit_requests,
                    window_seconds=settings.rate_limit_window_seconds,
                    key_prefix="palimpsesto:ratelimit:general",
                ),
                RedisStore(
                    url=settings.rate_limit_redis_url,
                    max_requests=settings.rate_limit_auth_requests,
                    window_seconds=settings.rate_limit_window_seconds,
                    key_prefix="palimpsesto:ratelimit:auth",
                ),
            )
        return (
            InMemoryStore(settings.rate_limit_requests, settings.rate_limit_window_seconds),
            InMemoryStore(settings.rate_limit_auth_requests, settings.rate_limit_window_seconds),
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Admit the request downstream or reject it with 429.

        Non-HTTP scopes (lifespan/websocket) pass through untouched
        and uncounted, as do exempt infra paths and every request
        while limiting is disabled. The downstream app's exceptions
        (including client disconnects) propagate unchanged; only
        store failures are caught, and they fail open.

        Args:
            scope: ASGI connection scope (`path`/`client`/`headers`
                are read; everything else forwards as-is).
            receive: Receive callable, forwarded untouched.
            send: Send callable; wrapped only on the general-tier
                admit path, to observe 401 responses.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if not settings.rate_limit_enabled or scope.get("path") in EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        key = client[0] if client else "unknown"

        try:
            unauthenticated = _is_unauthenticated(scope)
            store = self._auth if unauthenticated else self._general
            if not unauthenticated:
                # Auth-failure pre-check (count-only): a credentialed
                # client that burned its auth budget guessing
                # credentials is rejected before any tier check, dummy
                # credential header or not. Skipped for unauthenticated
                # requests: their tier store IS the auth store, so the
                # check below already returns the same 429 verdict
                # without a second store round-trip.
                peek = getattr(self._auth, "peek", None)
                if peek is not None:
                    allowed, retry_after = await peek(key)
                    if not allowed:
                        await _send_too_many(send, retry_after)
                        return
            allowed, retry_after = await store.check(key)
        except Exception:
            # A broken store (e.g. Redis down, missing extra) must never
            # take the whole API down as unhandled 500s: fail OPEN loudly.
            # Availability wins over limiting; the exception is logged for
            # operators and limiting resumes when the store recovers.
            logger.exception("rate limit store check failed; failing open")
            await self.app(scope, receive, send)
            return
        if not allowed:
            await _send_too_many(send, retry_after)
            return
        if store is self._auth:
            await self.app(scope, receive, send)
            return

        status: int | None = None

        async def _send(message: Message) -> None:
            """Forward downstream messages, noting a 401 response start."""
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, _send)
        if status == 401:
            # Record the failed authentication against the auth-tier
            # budget (header-less requests already drew from it above).
            try:
                await self._auth.check(key)
            except Exception:  # noqa: BLE001 - best effort; response already produced
                logger.exception("rate limit auth-failure record failed; failing open")

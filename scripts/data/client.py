"""Polite, resumable HTTP client for data fetchers (DA1).

- identifying User-Agent built from a contact placeholder;
- rate limiting (`min_interval` seconds between requests);
- exponential backoff with jitter, honouring `Retry-After`;
- ETag / If-Modified-Since caching;
- never suppresses errors: exhausted retries raise `PoliteClientError`.
"""

from __future__ import annotations

import hashlib
import random
import threading
import time
from email.utils import formatdate
from pathlib import Path
from typing import Any

import httpx

_RETRYABLE = {429, 500, 502, 503, 504}


class PoliteClientError(RuntimeError):
    """Raised when a fetch fails after all retries."""


class PoliteClient:
    """Small synchronous HTTP client implementing the polite-fetch rules."""

    def __init__(
        self,
        *,
        contact: str,
        min_interval: float = 1.0,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        cache_dir: Path | None = None,
        timeout: float = 30.0,
    ) -> None:
        """Configure the client.

        Args:
            contact: Contact placeholder for the User-Agent.
            min_interval: Minimum seconds between requests (default 1.0 = 1 req/s).
            max_retries: Number of retries after the first request.
            backoff_base: Base seconds for exponential backoff.
            cache_dir: Optional directory for ETag/body cache files.
            timeout: Per-request timeout in seconds.
        """
        self.contact = contact
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.cache_dir = cache_dir
        self._client = httpx.Client(
            timeout=timeout,
            headers={
                "User-Agent": f"Palimpsesto-DataFetch/0.1 (contact: {contact})",
                "Accept": "text/html, application/xml, text/plain, application/json",
            },
        )
        self._lock = threading.Lock()
        self._last_request = 0.0
        if cache_dir is not None:
            cache_dir.mkdir(parents=True, exist_ok=True)

    def __enter__(self) -> PoliteClient:
        """Enter the context manager."""
        return self

    def __exit__(self, *_: object) -> None:
        """Close the underlying httpx client."""
        self._client.close()

    def _throttle(self) -> None:
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()

    def _cache_paths(self, url: str) -> tuple[Path, Path]:
        if self.cache_dir is None:
            raise RuntimeError("cache_dir is required for cache paths")
        name = httpx.URL(url).path.rstrip("/").replace("/", "_") or "index"
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
        base = self.cache_dir / f"{name}-{digest}"
        return base.with_suffix(".body"), base.with_suffix(".etag")

    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        """Fetch `url` politely, with retries and conditional caching.

        Args:
            url: Absolute HTTP(S) URL.
            params: Optional query parameters.

        Returns:
            The final `httpx.Response`.

        Raises:
            PoliteClientError: If all retries are exhausted.
        """
        headers: dict[str, str] = {}
        body_path: Path | None = None
        etag_path: Path | None = None
        if self.cache_dir is not None:
            body_path, etag_path = self._cache_paths(url)
            if etag_path.exists() and body_path.exists():
                headers["If-None-Match"] = etag_path.read_text(encoding="utf-8")
            elif body_path.exists():
                headers["If-Modified-Since"] = formatdate(body_path.stat().st_mtime, usegmt=True)

        last_error = ""
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                response = self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                last_error = f"network error: {exc}"
            else:
                if response.status_code == 304 and body_path is not None:
                    return httpx.Response(200, text=body_path.read_text(encoding="utf-8"))
                if response.status_code < 400:
                    self._store(response, body_path, etag_path)
                    return response
                retry_after = response.headers.get("Retry-After")
                last_error = f"HTTP {response.status_code}"
                if response.status_code not in _RETRYABLE:
                    break
                if retry_after and retry_after.isdigit():
                    time.sleep(min(float(retry_after), 60.0))
                    continue
            if attempt >= self.max_retries:
                break
            delay = self.backoff_base * (2**attempt)
            delay += random.uniform(0, delay * 0.1)  # jitter
            time.sleep(delay)
        raise PoliteClientError(f"failed to fetch {url}: {last_error}")

    def _store(
        self,
        response: httpx.Response,
        body_path: Path | None,
        etag_path: Path | None,
    ) -> None:
        if body_path is None:
            return
        if etag_path is None:
            raise RuntimeError("etag_path is required when storing a cached body")
        body_path.write_text(response.text, encoding="utf-8")
        etag = response.headers.get("ETag")
        if etag:
            etag_path.write_text(etag, encoding="utf-8")

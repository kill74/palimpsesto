"""Microsoft Graph client with SSRF allow-list and polite retries.

Only `https://graph.microsoft.com` may be contacted; pagination links are
re-validated so a malicious `@odata.nextLink` cannot redirect the client to
another host. 429/5xx are retried honouring `Retry-After`.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

import httpx

GRAPH_HOST = "graph.microsoft.com"
_RETRYABLE = {429, 500, 502, 503, 504}


class GraphError(RuntimeError):
    """Graph request failed, or a URL was outside the allow-list."""


def validate_graph_url(url: str) -> str:
    """Return `url` if it is https Graph, else raise `GraphError` (SSRF guard).

    Args:
        url: Absolute URL to validate.

    Returns:
        The same URL when allowed.

    Raises:
        GraphError: If scheme is not https or host is not graph.microsoft.com.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != GRAPH_HOST:
        raise GraphError(f"refusing non-Graph URL: {url}")
    return url


class GraphClient:
    """Minimal async Graph JSON client (token injected, no auth logic here)."""

    def __init__(
        self,
        token: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 2,
        backoff: float = 0.5,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """Configure the client. `token` is a bearer access token."""
        self._token = token
        self._timeout = timeout
        self._max_retries = max_retries
        self._backoff = backoff
        self._client = client or httpx.AsyncClient(follow_redirects=False, timeout=timeout)

    async def __aenter__(self) -> GraphClient:
        """Enter the context manager."""
        return self

    async def __aexit__(self, *_exc: object) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    async def get_json(self, url: str) -> dict[str, Any]:
        """GET a Graph URL as JSON with bounded retries.

        Args:
            url: Absolute Graph URL (validated).

        Returns:
            Parsed JSON object.

        Raises:
            GraphError: On a non-retryable status, exhausted retries, or bad JSON.
        """
        validate_graph_url(url)
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        last: str = ""
        for attempt in range(self._max_retries + 1):
            delay = self._backoff * (2**attempt)
            if delay:
                delay += random.uniform(0, delay * 0.1)
            try:
                response = await self._client.get(url, headers=headers, timeout=self._timeout)
            except httpx.HTTPError as exc:
                last = f"transport error: {exc}"
            else:
                if response.status_code < 400:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        raise GraphError("Graph returned invalid JSON") from exc
                    if not isinstance(data, dict):
                        raise GraphError("Graph returned a non-object JSON payload")
                    return data
                last = f"HTTP {response.status_code}"
                if response.status_code not in _RETRYABLE:
                    raise GraphError(f"Graph request failed: {last}")
                retry_after = response.headers.get("Retry-After", "")
                if isinstance(retry_after, str) and retry_after.strip().isdigit():
                    delay = float(min(int(retry_after), 60))
            if attempt < self._max_retries:
                await asyncio.sleep(delay)
        raise GraphError(f"Graph request failed after retries: {last}")

    async def get_bytes(self, url: str, *, max_bytes: int = 50 * 1024 * 1024) -> bytes:
        """GET a Graph URL as bytes with bounded retries and a size limit.

        Args:
            url: Absolute Graph URL (validated against the allow-list).
            max_bytes: Maximum accepted payload size.

        Returns:
            Response body.

        Raises:
            GraphError: On non-retryable status, exhausted retries, or oversized body.
        """
        validate_graph_url(url)
        headers = {"Authorization": f"Bearer {self._token}"}
        last = ""
        for attempt in range(self._max_retries + 1):
            delay = self._backoff * (2**attempt)
            if delay:
                delay += random.uniform(0, delay * 0.1)
            try:
                response = await self._client.get(url, headers=headers, timeout=self._timeout)
            except httpx.HTTPError as exc:
                last = f"transport error: {exc}"
            else:
                if response.status_code < 400:
                    if len(response.content) > max_bytes:
                        raise GraphError(f"Graph content exceeds {max_bytes} bytes")
                    return response.content
                last = f"HTTP {response.status_code}"
                if response.status_code not in _RETRYABLE:
                    raise GraphError(f"Graph request failed: {last}")
                retry_after = response.headers.get("Retry-After", "")
                if isinstance(retry_after, str) and retry_after.strip().isdigit():
                    delay = float(min(int(retry_after), 60))
            if attempt < self._max_retries:
                await asyncio.sleep(delay)
        raise GraphError(f"Graph request failed after retries: {last}")

    async def iter_pages(self, url: str) -> AsyncIterator[dict[str, Any]]:
        """Yield each page object, following `@odata.nextLink` (validated).

        Args:
            url: Initial absolute Graph URL.

        Yields:
            dict[str, Any]: Each JSON page object (the caller reads `value` and
            the delta link). Pagination links are validated before use.
        """
        next_url: str | None = url
        while next_url:
            page = await self.get_json(next_url)
            yield page
            next_url = page.get("@odata.nextLink")
            if next_url is not None:
                validate_graph_url(str(next_url))

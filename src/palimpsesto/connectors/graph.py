"""Microsoft Graph client with an SSRF allow-list and polite retries.

Security policy, in one place so callers cannot accidentally bypass it:

* JSON/entry URLs must be ``https`` on exactly ``graph.microsoft.com``
  (:func:`validate_graph_url`). Pagination links (``@odata.nextLink``) are
  re-validated before use, so a hostile or compromised response cannot
  steer the client (and its bearer token) to another host.
* Downloads are the one deliberate exception: Drive-item content answers
  with a redirect to a pre-signed URL on a different host, so
  ``get_bytes`` follows at most 3 ``https`` hops to *any* host -- but it
  strips the ``Authorization`` header whenever the origin (host or
  effective port) changes, or the redirect target carries userinfo, and
  never sends the token to a non-https target. Once stripped, the header
  stays stripped for the rest of that request.
* Redirects are never auto-followed by httpx (``follow_redirects=False``
  everywhere); every hop above goes through the policy checks.
* Retries are bounded and polite: 429/5xx and transport errors retry with
  exponential backoff plus jitter, honouring an integer ``Retry-After``
  capped at 60s (an HTTP-date ``Retry-After`` is ignored). Non-retryable
  statuses fail immediately as ``GraphError``.

Failure modes are explicit: ``GraphError`` covers disallowed URLs, bad
JSON, non-object payloads, exhausted retries, redirect abuse, and
oversized downloads. Download size is enforced *while streaming*
(abort at ``max_bytes``, default 50 MiB) rather than after the whole body
is already in memory -- though the accepted body is still buffered whole
on success.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import SplitResult, urljoin, urlsplit

import httpx

GRAPH_HOST = "graph.microsoft.com"
# Statuses worth retrying: throttling (429) and transient server errors.
# Other 4xx are caller/auth errors -- retrying them only delays failure.
_RETRYABLE = {429, 500, 502, 503, 504}
_REDIRECT_STATUS = {301, 302, 303, 307, 308}
# Download redirects: enough for Graph -> pre-signed URL, few enough that a
# redirect loop cannot pin the connection.
_MAX_REDIRECTS = 3
# JSON pages are metadata-only; bounding them far above any real Graph
# page keeps a hostile/broken body from buffering without limit (the
# streaming equivalent of get_bytes' download cap).
_MAX_JSON_BYTES = 16 * 1024 * 1024


class GraphError(RuntimeError):
    """A Graph request failed, or a URL fell outside the SSRF allow-list."""


def validate_graph_url(url: str) -> str:
    """Return ``url`` unchanged iff it is https on ``graph.microsoft.com``.

    This is the SSRF guard applied to every caller-supplied URL and every
    ``@odata.nextLink`` before it is fetched: the scheme must be ``https``
    and the parsed hostname must be exactly ``GRAPH_HOST``. A relative URL
    (no scheme/host) is therefore refused, as is any look-alike host.

    Args:
        url: Absolute URL to validate.

    Returns:
        The same URL string, unmodified, when allowed.

    Raises:
        GraphError: If the scheme is not ``https``, the hostname is not
            ``graph.microsoft.com``, or the port is invalid/non-default
            (reading ``.port`` raises ``ValueError`` for out-of-range
            ports, which must stay inside the ``GraphError`` contract).
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != GRAPH_HOST:
        raise GraphError(f"refusing non-Graph URL: {url}")
    if _safe_port(parts, url) not in (None, 443):
        raise GraphError(f"refusing non-default Graph port: {url}")
    return url


def _safe_port(parts: SplitResult, url: str) -> int | None:
    """Return ``parts.port``, converting out-of-range-port ``ValueError``.

    ``SplitResult.port`` raises ``ValueError`` for ports > 65535; every
    URL the client touches funnels through here so that failure stays a
    ``GraphError`` instead of escaping as a bare ``ValueError`` (or an
    httpx ``ExceptionGroup``) past callers that only catch ``GraphError``.
    """
    try:
        return parts.port
    except ValueError as exc:
        raise GraphError(f"invalid port in URL: {url}") from exc


class GraphClient:
    """Minimal async Graph client: injected bearer token, no auth logic here.

    Token acquisition/refresh is the caller's problem; this client only
    attaches ``Authorization: Bearer <token>`` (subject to the redirect
    auth-strip policy in ``get_bytes``) and applies the SSRF allow-list,
    retry and size-cap policies from the module docstring. One client may
    serve many concurrent requests; close it (or use it as an async
    context manager) when done if it owns its underlying httpx client.
    """

    def __init__(
        self,
        token: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 2,
        backoff: float = 0.5,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """Configure the client around a static bearer token.

        Args:
            token: Bearer access token sent as ``Authorization``. Stored
                as given; there is no refresh -- a long-lived caller must
                build a new client (or rotate via a new instance) when the
                token expires.
            timeout: Per-request timeout in seconds, passed explicitly on
                every request (so it also governs an injected client).
            max_retries: Additional attempts after the first, for retryable
                statuses and transport errors (default 2, i.e. up to 3
                attempts total; 0 disables retries).
            backoff: Base delay in seconds for exponential backoff
                (``backoff * 2**attempt`` plus up to 10% jitter; an integer
                ``Retry-After`` header overrides it, capped at 60s).
            client: Optional shared ``httpx.AsyncClient``. When supplied it
                is used as-is and *not* closed by this client; when omitted
                this client creates one with redirects disabled and owns it.
        """
        self._token = token
        self._timeout = timeout
        self._max_retries = max_retries
        self._backoff = backoff
        # Only close a client we created; an injected shared client belongs
        # to its caller.
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(follow_redirects=False, timeout=timeout)

    async def __aenter__(self) -> GraphClient:
        """Enter the async context manager, returning this client unchanged.

        Returns:
            This client, for use in an ``async with`` block.
        """
        return self

    async def __aexit__(self, *_exc: object) -> None:
        """Exit the context manager, closing the HTTP client if owned.

        The exception info supplied by the ``async with`` protocol is
        ignored: exceptions are never suppressed here.
        """
        await self.close()

    async def close(self) -> None:
        """Close the underlying httpx client, but only if this instance created it.

        An injected shared client belongs to its caller and is left open.
        Safe to call via ``__aexit__``; explicit callers should prefer the
        context-manager form so cleanup also runs on exceptions.
        """
        if self._owns_client:
            await self._client.aclose()

    async def get_json(self, url: str) -> dict[str, Any]:
        """GET a Graph URL as a JSON object, with bounded polite retries.

        Redirects are never followed here: any 3xx is a non-retryable
        failure (content downloads, which legitimately redirect, belong in
        :meth:`get_bytes`). Success requires status < 300 *and* a body that
        parses to a JSON object -- a JSON array/string payload is rejected
        so callers can rely on the ``dict`` return contract.

        Args:
            url: Absolute Graph URL; validated against the SSRF allow-list
                before any request is made.

        Returns:
            The parsed JSON object.

        Raises:
            GraphError: If the URL is disallowed; the status is
                non-retryable; retries (429/5xx/transport, honouring
                integer ``Retry-After`` capped at 60s) are exhausted; or
                the body is invalid/non-object JSON.
        """
        validate_graph_url(url)
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        last: str = ""
        for attempt in range(self._max_retries + 1):
            delay = self._backoff * (2**attempt)
            if delay:
                delay += random.uniform(0, delay * 0.1)
            try:
                async with self._client.stream(
                    "GET",
                    url,
                    headers=headers,
                    timeout=self._timeout,
                    follow_redirects=False,
                ) as response:
                    if response.status_code < 300:
                        chunks: list[bytes] = []
                        total = 0
                        async for chunk in response.aiter_bytes():
                            total += len(chunk)
                            if total > _MAX_JSON_BYTES:
                                raise GraphError(f"Graph JSON body exceeds {_MAX_JSON_BYTES} bytes")
                            chunks.append(chunk)
                        try:
                            data = json.loads(b"".join(chunks))
                        except ValueError as exc:
                            raise GraphError("Graph returned invalid JSON") from exc
                        if not isinstance(data, dict):
                            raise GraphError("Graph returned a non-object JSON payload")
                        return data
                    last = f"HTTP {response.status_code}"
                    if response.status_code not in _RETRYABLE:
                        raise GraphError(f"Graph request failed: {last}")
                    retry_after = response.headers.get("Retry-After", "")
                    if isinstance(retry_after, str) and retry_after.strip().isdigit() and len(retry_after.strip()) <= 6:
                        delay = float(min(int(retry_after), 60))
            except GraphError:
                raise
            except httpx.InvalidURL as exc:
                raise GraphError(f"invalid Graph URL: {url}") from exc
            except httpx.HTTPError as exc:
                last = f"transport error: {exc}"
            if attempt < self._max_retries:
                await asyncio.sleep(delay)
        raise GraphError(f"Graph request failed after retries: {last}")

    async def get_bytes(self, url: str, *, max_bytes: int = 50 * 1024 * 1024) -> bytes:
        """GET a Graph URL as bytes, following bounded pre-signed redirects.

        ``get_json`` refuses redirects, but drive-item content answers with
        a 3xx to a pre-signed download URL, so this method follows at most
        ``_MAX_REDIRECTS`` (3) redirect hops. Each target (relative
        ``Location`` values resolved against the current URL) must be
        ``https``; unlike entry URLs it need not be on
        ``graph.microsoft.com``, because the pre-signed host is not known
        in advance. The bearer token is stripped from the request whenever
        the target's origin (hostname, effective port) differs from the
        current URL's, or the target embeds userinfo -- an ``https`` target
        on the *same* origin keeps the header. Stripping is permanent for
        the rest of the redirect chain, and a retry restarts from the
        original URL with a fresh header set.

        The size cap is enforced while streaming: the download aborts as
        soon as ``max_bytes`` is exceeded instead of after the whole body
        has been buffered (the accepted body is still joined in memory on
        success, so callers should keep ``max_bytes`` sane).

        Args:
            url: Absolute Graph URL; validated against the allow-list
                before any request is made.
            max_bytes: Maximum accepted payload size in bytes (default
                50 MiB). Exceeding it is a non-retryable failure.

        Returns:
            The complete response body as bytes.

        Raises:
            GraphError: If the URL is disallowed; a redirect lacks
                ``Location``, is non-https, or exceeds the hop limit; the
                status is non-retryable; retries (429/5xx/transport) are
                exhausted; or the streamed body exceeds ``max_bytes``.
        """
        validate_graph_url(url)
        base_headers = {"Authorization": f"Bearer {self._token}"}
        last = ""
        for attempt in range(self._max_retries + 1):
            delay = self._backoff * (2**attempt)
            if delay:
                delay += random.uniform(0, delay * 0.1)
            current_url = url
            headers = dict(base_headers)
            for _hop in range(_MAX_REDIRECTS + 1):
                try:
                    async with self._client.stream(
                        "GET",
                        current_url,
                        headers=headers,
                        timeout=self._timeout,
                        follow_redirects=False,
                    ) as response:
                        if response.status_code in _REDIRECT_STATUS:
                            # Drive-item content answers with a redirect to a
                            # pre-signed download URL. Follow at most
                            # _MAX_REDIRECTS https hops; strip Authorization
                            # whenever the host changes.
                            location = response.headers.get("Location", "")
                            if not location:
                                raise GraphError("Graph redirect without Location")
                            next_url = urljoin(current_url, location)
                            parts = urlsplit(next_url)
                            if parts.scheme != "https" or not parts.hostname:
                                raise GraphError("refusing non-https Graph redirect")
                            current_parts = urlsplit(current_url)
                            origin_changed = (
                                parts.hostname,
                                _safe_port(parts, next_url) or 443,
                            ) != (
                                current_parts.hostname,
                                _safe_port(current_parts, current_url) or 443,
                            )
                            if origin_changed or parts.username or parts.password:
                                headers.pop("Authorization", None)
                            current_url = next_url
                            continue
                        if response.status_code < 300:
                            # Streamed with a running cap: the size limit
                            # aborts the download instead of being checked
                            # after the whole body is already in memory.
                            chunks: list[bytes] = []
                            total = 0
                            async for chunk in response.aiter_bytes():
                                total += len(chunk)
                                if total > max_bytes:
                                    raise GraphError(f"Graph content exceeds {max_bytes} bytes")
                                chunks.append(chunk)
                            return b"".join(chunks)
                        last = f"HTTP {response.status_code}"
                        if response.status_code not in _RETRYABLE:
                            raise GraphError(f"Graph request failed: {last}")
                        retry_after = response.headers.get("Retry-After", "")
                        if isinstance(retry_after, str) and retry_after.strip().isdigit() and len(retry_after.strip()) <= 6:
                            delay = float(min(int(retry_after), 60))
                        break
                except GraphError:
                    raise
                except httpx.InvalidURL as exc:
                    raise GraphError(f"invalid Graph URL: {current_url}") from exc
                except httpx.HTTPError as exc:
                    last = f"transport error: {exc}"
                    break
            else:
                raise GraphError("Graph redirect limit exceeded")
            if attempt < self._max_retries:
                await asyncio.sleep(delay)
        raise GraphError(f"Graph request failed after retries: {last}")

    async def iter_pages(self, url: str) -> AsyncIterator[dict[str, Any]]:
        """Yield each JSON page, following ``@odata.nextLink`` after re-validation.

        This is an async generator: nothing is fetched until the first
        ``__anext__``, and because validation of a page's ``nextLink``
        happens when iteration resumes past the ``yield``, a hostile link
        is rejected before it is ever requested -- but only once the caller
        asks for the next page. A missing/non-string-shaped link ends (or
        fails) iteration exactly as ``get_json``/validation dictate; the
        separate ``@odata.deltaLink`` is *not* followed here and is left
        for the caller to persist as the resume token.

        Args:
            url: Initial absolute Graph URL (validated via ``get_json``).

        Yields:
            dict[str, Any]: Each JSON page object; callers read ``value``
            (and, on the last page, the delta link) from it.
            ``GraphError`` from a failed page fetch or a malformed /
            off-allow-list next link propagates out of the iteration.
        """
        next_url: str | None = url
        while next_url:
            page = await self.get_json(next_url)
            yield page
            next_url = page.get("@odata.nextLink")
            if next_url is not None:
                validate_graph_url(str(next_url))

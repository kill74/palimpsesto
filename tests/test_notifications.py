"""Tests for best-effort webhook notifications (no real network; respx)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx

from palimpsesto.config import settings
from palimpsesto.notifications import (
    CONTRADICTION_CREATED,
    SIGNATURE_HEADER,
    VERSION_CREATED,
    notify,
)

HOOK = "https://hooks.example.test/palimpsesto"


def _configure(monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> None:
    """Point the shared settings at a test webhook, with sane defaults."""
    values: dict[str, Any] = {
        "notification_webhook_url": HOOK,
        "notification_webhook_secret": "",
        "notification_webhook_timeout_s": 5.0,
        "notification_events": "",
    }
    values.update(overrides)
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)


@pytest.mark.asyncio
@respx.mock
async def test_disabled_when_url_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty webhook URL disables notifications entirely (no request)."""
    _configure(monkeypatch, notification_webhook_url="")
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))

    await notify(CONTRADICTION_CREATED, {"contradiction_id": 1})

    assert not route.called


@pytest.mark.asyncio
@respx.mock
async def test_events_filter_miss_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """An event absent from the configured filter is not delivered."""
    _configure(monkeypatch, notification_events="version.created")
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))

    await notify(CONTRADICTION_CREATED, {"contradiction_id": 1})

    assert not route.called


@pytest.mark.asyncio
@respx.mock
async def test_events_filter_hit_with_whitespace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Filter entries tolerate surrounding whitespace and empty entries."""
    _configure(monkeypatch, notification_events=" version.created , ")
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))

    await notify(VERSION_CREATED, {"version_id": 7})

    assert route.called


@pytest.mark.asyncio
@respx.mock
async def test_success_posts_signed_body(monkeypatch: pytest.MonkeyPatch) -> None:
    """Success POSTs {event, timestamp, payload} with a verifiable HMAC."""
    _configure(monkeypatch, notification_webhook_secret="s3cret")
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))
    payload = {"version_id": 7, "document_id": 3, "version_no": 2, "status": "vigente"}

    await notify(VERSION_CREATED, payload)

    assert route.called
    request = route.calls.last.request
    assert str(request.url) == HOOK
    assert request.headers["Content-Type"] == "application/json"
    expected = "sha256=" + hmac.new(b"s3cret", request.content, hashlib.sha256).hexdigest()
    assert request.headers[SIGNATURE_HEADER] == expected
    body = json.loads(request.content)
    assert body["event"] == VERSION_CREATED
    assert body["payload"] == payload
    assert datetime.fromisoformat(body["timestamp"]).tzinfo is not None
    assert datetime.fromisoformat(body["timestamp"]).utcoffset() == UTC.utcoffset(None)


@pytest.mark.asyncio
@respx.mock
async def test_success_without_secret_has_no_signature_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a configured secret, no signature header is sent."""
    _configure(monkeypatch)
    route = respx.post(HOOK).mock(return_value=httpx.Response(200, json={"ok": True}))

    await notify(CONTRADICTION_CREATED, {"contradiction_id": 9})

    assert route.called
    request = route.calls.last.request
    assert SIGNATURE_HEADER not in request.headers
    assert json.loads(request.content)["event"] == CONTRADICTION_CREATED


@pytest.mark.asyncio
@respx.mock
async def test_http_error_status_is_swallowed_and_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An HTTP error status logs a warning and never raises."""
    _configure(monkeypatch)
    respx.post(HOOK).mock(return_value=httpx.Response(500, text="boom"))

    with caplog.at_level(logging.WARNING, logger="palimpsesto.notifications"):
        await notify(VERSION_CREATED, {"version_id": 1})

    assert "HTTP 500" in caplog.text
    assert VERSION_CREATED in caplog.text


@pytest.mark.asyncio
@respx.mock
async def test_timeout_is_swallowed_and_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A transport timeout logs a warning and never raises."""
    _configure(monkeypatch)
    respx.post(HOOK).mock(side_effect=httpx.TimeoutException("timed out"))

    with caplog.at_level(logging.WARNING, logger="palimpsesto.notifications"):
        await notify(VERSION_CREATED, {"version_id": 1})

    assert "TimeoutException" in caplog.text


@pytest.mark.asyncio
@respx.mock
async def test_non_serializable_payload_is_swallowed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A payload that cannot be serialized logs a warning and never raises."""
    _configure(monkeypatch)
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))

    with caplog.at_level(logging.WARNING, logger="palimpsesto.notifications"):
        await notify(VERSION_CREATED, {"bad": object()})

    assert not route.called
    assert "TypeError" in caplog.text


@pytest.mark.asyncio
@respx.mock
async def test_unexpected_exception_is_swallowed_and_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Any other transport failure logs a warning and never raises."""
    _configure(monkeypatch)
    respx.post(HOOK).mock(side_effect=RuntimeError("kaput"))

    with caplog.at_level(logging.WARNING, logger="palimpsesto.notifications"):
        await notify(CONTRADICTION_CREATED, {"contradiction_id": 1})

    assert "RuntimeError" in caplog.text

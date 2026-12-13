"""Best-effort outbound webhook notifications (pilot alerting).

Delivery contract, deliberately narrow so callers can fire-and-forget:

* Disabled by default: an empty ``notification_webhook_url`` returns
  immediately without any network activity.
* Filtered: when ``notification_events`` is non-empty, only the listed
  comma-separated event types are sent; when empty, every event sent to
  :func:`notify` is delivered.
* Signed: the exact request body bytes are HMAC-SHA256 signed with
  ``notification_webhook_secret`` (when configured) and sent as
  ``X-Palimpsesto-Signature: sha256=<hexdigest>``, so receivers can verify
  authenticity without re-serializing JSON.
* Never raises: HTTP errors, timeouts and any other transport failure are
  logged as warnings and swallowed. Notification delivery must never break
  the request that produced the event, so callers need no guard of their own.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime
from typing import Any

import httpx

from palimpsesto.config import settings

logger = logging.getLogger(__name__)

CONTRADICTION_CREATED = "contradiction.created"
VERSION_CREATED = "version.created"
VERSION_REACTIVATED = "version.reactivated"
VERSION_REVOKED = "version.revoked"
SIGNATURE_HEADER = "X-Palimpsesto-Signature"

__all__ = [
    "CONTRADICTION_CREATED",
    "SIGNATURE_HEADER",
    "VERSION_CREATED",
    "VERSION_REACTIVATED",
    "VERSION_REVOKED",
    "notify",
]


def _is_enabled_for(event_type: str) -> bool:
    """Return whether ``event_type`` passes the configured events filter.

    Args:
        event_type: Event being considered for delivery.

    Returns:
        ``True`` when ``notification_events`` is empty (all events enabled)
        or names ``event_type`` exactly; ``False`` otherwise. Entries are
        comma-separated and surrounding whitespace is ignored.
    """
    configured = settings.notification_events
    if not configured.strip():
        return True
    allowed = {name.strip() for name in configured.split(",") if name.strip()}
    return event_type in allowed


def _signature(body: bytes, secret: str) -> str:
    """Return the ``sha256=<hmac hexdigest>`` signature header value.

    Args:
        body: Exact request body bytes that will be sent.
        secret: HMAC key from configuration.

    Returns:
        Header value in the ``sha256=<hexdigest>`` form receivers expect.
    """
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


async def notify(event_type: str, payload: dict[str, Any]) -> None:
    """Best-effort POST of one event to the configured webhook, if any.

    The body is ``{"event", "timestamp", "payload"}`` serialized with sorted
    keys and compact separators; that exact byte string is both sent and
    (when a secret is configured) HMAC-signed. A non-2xx/3xx response is
    logged as a warning and otherwise ignored — there are no retries, by
    design: the caller is a request path that must not wait on alerting.

    Args:
        event_type: Dotted event name, e.g. ``"contradiction.created"``.
        payload: JSON-serializable event details (ids, status, scores).

    Returns:
        ``None`` always; this coroutine never raises.
    """
    url = settings.notification_webhook_url
    if not url:
        return
    if not _is_enabled_for(event_type):
        return
    try:
        body = json.dumps(
            {
                "event": event_type,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": payload,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if settings.notification_webhook_secret:
            headers[SIGNATURE_HEADER] = _signature(body, settings.notification_webhook_secret)
        async with httpx.AsyncClient(timeout=settings.notification_webhook_timeout_s) as client:
            response = await client.post(url, content=body, headers=headers)
    except Exception as exc:  # noqa: BLE001 - best-effort: delivery must never break the caller
        logger.warning(
            "notification webhook failed for event %s: %s: %s",
            event_type,
            type(exc).__name__,
            exc,
        )
        return
    if response.status_code >= 400:
        logger.warning(
            "notification webhook returned HTTP %s for event %s",
            response.status_code,
            event_type,
        )

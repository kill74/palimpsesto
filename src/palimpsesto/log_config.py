"""Logging configuration (text or structured JSON).

``PALIMPSESTO_LOG_FORMAT=json`` emits one JSON object per line with
stable fields (timestamp, level, logger, message, plus exception info
and any non-reserved ``extra`` fields), suitable for log aggregation.
Default ``text`` preserves uvicorn/typer output untouched.

Scope note: ``configure_logging`` operates on the *root* logger's
handlers only. Loggers with their own handlers (e.g. uvicorn's, once
uvicorn has configured them) keep their own formatting — call this
before/without such per-logger setup if JSON for everything is wanted.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

# Standard LogRecord attributes: consumed (or deliberately dropped) by
# JsonFormatter instead of being copied verbatim into the payload.
_RESERVED = {
    "name",
    "msg",
    "args",
    "levelname",
    "levelno",
    "pathname",
    "filename",
    "module",
    "exc_info",
    "exc_text",
    "stack_info",
    "lineno",
    "funcName",
    "created",
    "msecs",
    "relativeCreated",
    "thread",
    "threadName",
    "processName",
    "process",
    "taskName",
    "message",
    "asctime",
}


class JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON objects.

    Reserved ``LogRecord`` attributes are consumed into the stable
    fields (``timestamp``/``level``/``logger``/``message``/
    ``exception``); every remaining non-private attribute (typically
    caller-supplied ``extra={"request_id": ...}``) is copied through,
    falling back to ``repr`` for values JSON cannot serialize and to
    ``str`` via ``default=`` as a final safety net — formatting a log
    line must never raise into application code.
    """

    def format(self, record: logging.LogRecord) -> str:
        """Serialize a log record to a single-line JSON string.

        Sets ``record.message`` first for parity with
        ``logging.Formatter`` (caplog and other handlers read the
        rendered message back off the record).

        Args:
            record: The log record to serialize.

        Returns:
            One line of JSON.
        """
        record.message = record.getMessage()  # parity with logging.Formatter (caplog etc.)
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                try:
                    json.dumps(value)
                except (TypeError, ValueError):
                    value = repr(value)
                payload[key] = value
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str | None = None, log_format: str | None = None) -> None:
    """Apply level (and, for JSON, formatter) to the root logger's handlers.

    The level is (re)applied on every call. Format handling is
    asymmetric by design: ``json`` swaps a ``JsonFormatter`` onto every
    existing root handler (adding a ``StreamHandler`` if the root has
    none), while any other value returns after setting the level only —
    so JSON handlers installed by an earlier call are *not* reverted by
    a later text call, and unrecognized format strings silently behave
    as text. Repeated JSON calls are idempotent (same formatter type
    replaced with an equivalent instance); switching formats requires
    a process restart or manual handler surgery.

    Args:
        level: Log level name; defaults to ``settings.log_level``.
            Normalized to upper case before ``setLevel``; an unknown
            level name surfaces as ``ValueError`` from ``logging``.
        log_format: ``"json"`` for structured output, anything else for
            text; defaults to ``settings.log_format``. Case-insensitive.
    """
    from palimpsesto.config import settings

    level = (level or settings.log_level).upper()
    log_format = (log_format or settings.log_format).lower()
    root = logging.getLogger()
    root.setLevel(level)
    if log_format != "json":
        return
    formatter: logging.Formatter = JsonFormatter()
    for handler in root.handlers:
        handler.setFormatter(formatter)
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        root.addHandler(handler)

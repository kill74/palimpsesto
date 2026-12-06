"""Logging configuration (text or structured JSON).

`PALIMPSESTO_LOG_FORMAT=json` emits one JSON object per line with stable
fields (timestamp, level, logger, message, plus exception info), suitable
for log aggregation. Default `text` preserves uvicorn/typer output.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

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
    """Format log records as single-line JSON."""

    def format(self, record: logging.LogRecord) -> str:
        """Serialize a log record to JSON (never raises on odd payloads)."""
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
    """Configure the root handler once (idempotent) for text or JSON output.

    Args:
        level: Log level name; defaults to `settings.log_level`.
        log_format: `text` or `json`; defaults to `settings.log_format`.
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

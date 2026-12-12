"""Tests for structured logging configuration."""

from __future__ import annotations

import json
import logging

from palimpsesto.log_config import JsonFormatter, configure_logging


def _record(**kwargs) -> logging.LogRecord:
    return logging.LogRecord(
        name=kwargs.get("name", "palimpsesto.test"),
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=kwargs.get("msg", "olá %s"),
        args=kwargs.get("args", ("mundo",)),
        exc_info=kwargs.get("exc_info"),
    )


def test_json_formatter_fields() -> None:
    payload = json.loads(JsonFormatter().format(_record()))
    assert payload["level"] == "INFO"
    assert payload["logger"] == "palimpsesto.test"
    assert payload["message"] == "olá mundo"
    assert "timestamp" in payload


def test_json_formatter_includes_exception() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        exc_info = sys.exc_info()
    payload = json.loads(JsonFormatter().format(_record(exc_info=exc_info)))
    assert "ValueError" in payload["exception"]


def test_configure_logging_json_is_idempotent() -> None:
    root = logging.getLogger()
    saved_level = root.level
    saved_handlers = root.handlers[:]
    saved = [(h, h.formatter) for h in root.handlers]
    try:
        configure_logging(level="WARNING", log_format="json")
        handler_count = len(root.handlers)
        configure_logging(level="WARNING", log_format="json")
        assert len(root.handlers) == handler_count
        assert root.level == logging.WARNING
        assert any(isinstance(h.formatter, JsonFormatter) for h in root.handlers)
    finally:
        # Restore the handler LIST too: configure_logging may have
        # added a handler that must not leak into later tests.
        root.handlers[:] = saved_handlers
        for handler, formatter in saved:
            handler.setFormatter(formatter)
        root.setLevel(saved_level)


def test_configure_logging_adds_handler_when_none() -> None:
    """With no root handler, a JSON stream handler is installed."""
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    root.handlers.clear()
    try:
        configure_logging(level="INFO", log_format="json")
        assert len(root.handlers) == 1
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
    finally:
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)

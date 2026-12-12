"""Tests for tracing configuration and the observability assets."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from palimpsesto.config import settings
from palimpsesto.observability import TracingMiddleware, configure_tracing, span

ROOT = Path(__file__).resolve().parent.parent


def test_tracing_disabled_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disabled tracing never configures a provider."""
    monkeypatch.setattr(settings, "otel_enabled", False)
    assert configure_tracing() is False


def test_span_context_manager_is_safe_without_sdk() -> None:
    """Spans are API-only no-ops when no SDK is installed; attributes never raise."""
    with span("test.operation", item="x", count=2) as current:
        assert current is not None


def test_tracing_middleware_preserves_response() -> None:
    """The middleware must not change status/body."""
    app = FastAPI()
    app.add_middleware(TracingMiddleware)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"ok": "1"}

    response = TestClient(app).get("/ping")
    assert response.status_code == 200
    assert response.json() == {"ok": "1"}


def test_real_sdk_provider_when_available() -> None:
    """With the SDK installed, tracing configures a real provider.

    Runs in a SUBPROCESS: configure_tracing(force=True) installs the
    process-global OTEL provider, which cannot be unset and would
    pollute every later test in this process.
    """
    import subprocess
    import sys

    pytest.importorskip("opentelemetry.sdk")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from palimpsesto.observability import configure_tracing; print(configure_tracing(force=True))",
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip().endswith("True")


def test_prometheus_alert_rules_reference_real_metrics() -> None:
    """Committed alert rules are valid YAML and use the metrics we expose."""
    alerts = yaml.safe_load((ROOT / "deploy/observability/alerts.yml").read_text(encoding="utf-8"))
    rules = [rule for group in alerts["groups"] for rule in group["rules"]]
    assert rules
    expressions = " ".join(str(r["expr"]) for r in rules)
    assert "palimpsesto_http_requests_total" in expressions
    assert "palimpsesto_http_request_duration_seconds" in expressions
    for rule in rules:
        assert rule.get("alert") and rule.get("for")


def test_prometheus_scrape_config_valid() -> None:
    """Scrape config targets the app's /metrics path."""
    config = yaml.safe_load(
        (ROOT / "deploy/observability/prometheus.yml").read_text(encoding="utf-8")
    )
    jobs = config["scrape_configs"]
    assert any(job.get("metrics_path") == "/metrics" for job in jobs)


def test_grafana_dashboard_is_valid_json() -> None:
    """Dashboard parses and its panels query the real metrics."""
    dashboard = json.loads(
        (ROOT / "deploy/observability/grafana-dashboard.json").read_text(encoding="utf-8")
    )
    assert dashboard["title"]
    queries = " ".join(str(p.get("targets", [{}])[0].get("expr", "")) for p in dashboard["panels"])
    assert "palimpsesto_http_requests_total" in queries

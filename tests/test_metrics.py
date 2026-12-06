"""Tests for the minimal Prometheus-text metrics registry."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from palimpsesto.api import metrics


@pytest.fixture(autouse=True)
def _reset() -> None:
    metrics.reset()


@pytest.fixture
def client() -> TestClient:
    """Hermetic API client (no real DB needed for these routes)."""
    from palimpsesto.api.main import app
    from palimpsesto.db.session import get_db

    async def _no_db():
        yield None

    app.dependency_overrides[get_db] = _no_db
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.clear()


def test_counter_and_summary_render() -> None:
    metrics.inc("palimpsesto_http_requests_total", {"method": "GET", "status": "200"})
    metrics.inc("palimpsesto_http_requests_total", {"method": "GET", "status": "200"})
    metrics.inc("palimpsesto_http_requests_total", {"method": "GET", "status": "500"})
    metrics.observe("palimpsesto_http_request_duration_seconds", 0.1, {"method": "GET"})
    metrics.observe("palimpsesto_http_request_duration_seconds", 0.3, {"method": "GET"})

    text = metrics.render()
    assert "# TYPE palimpsesto_http_requests_total counter" in text
    assert 'palimpsesto_http_requests_total{method="GET",status="200"} 2.0' in text
    assert 'palimpsesto_http_requests_total{method="GET",status="500"} 1.0' in text
    assert "# TYPE palimpsesto_http_request_duration_seconds summary" in text
    assert 'palimpsesto_http_request_duration_seconds_count{method="GET"} 2' in text
    assert 'palimpsesto_http_request_duration_seconds_sum{method="GET"} 0.4' in text


def test_render_is_deterministic_and_reset() -> None:
    metrics.inc("z_total")
    metrics.inc("a_total")
    lines = [line for line in metrics.render().splitlines() if not line.startswith("#")]
    assert lines == sorted(lines)
    metrics.reset()
    assert not [line for line in metrics.render().splitlines() if not line.startswith("#")]


def test_metrics_endpoint_disabled_by_default(client: TestClient) -> None:
    assert client.get("/metrics").status_code == 404


def test_metrics_endpoint_enabled(client: TestClient, monkeypatch) -> None:
    from palimpsesto.api import main as main_module

    monkeypatch.setattr(main_module.settings, "metrics_enabled", True)
    response = client.get("/health")
    assert response.status_code == 200
    body = client.get("/metrics")
    assert body.status_code == 200
    assert body.headers["content-type"].startswith("text/plain")
    assert "palimpsesto_http_requests_total" in body.text

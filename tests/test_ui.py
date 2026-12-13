"""Tests for the static web interface (``GET /ui`` and ``GET /ui/``).

The UI is an unauthenticated HTML shell mounted directly on the app
(like ``/`` and ``/health``); these tests pin its content type, its
Portuguese panel labels, that the served file really resolves on disk,
and that it stays out of the OpenAPI schema (so the fail-closed RBAC
registry coverage tests are unaffected).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

import palimpsesto.ui
from palimpsesto.api import main as main_module
from palimpsesto.api.routes import ui as ui_module


@pytest.fixture
def client() -> Iterator[TestClient]:
    """Yield a TestClient over the real app (no database needed for /ui)."""
    yield TestClient(main_module.app, raise_server_exceptions=False)


@pytest.mark.parametrize("path", ["/ui", "/ui/"])
def test_ui_serves_html_with_pt_pt_panels(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Palimpsesto" in response.text
    assert "Perguntar à base de conhecimento" in response.text
    assert "Pesquisar nos documentos" in response.text
    assert "Documentos e versões" in response.text
    assert "Comparar versões" in response.text
    assert "Caixa de entrada de contradições" in response.text
    assert "Chave de API" in response.text
    assert "Ingerir documento" in response.text
    assert 'id="upload-form"' in response.text
    assert 'id="timeline-panel"' in response.text
    assert 'id="timeline-list"' in response.text
    assert 'id="upload-drop-zone"' in response.text
    assert "/versions/upload" in response.text
    assert "/timeline" in response.text
    assert 'id="documents-updated"' in response.text
    assert 'id="contradictions-updated"' in response.text


def test_ui_and_ui_slash_serve_identical_content(client: TestClient) -> None:
    assert client.get("/ui").text == client.get("/ui/").text


def test_ui_index_file_resolves_and_matches_response(client: TestClient) -> None:
    index_path = ui_module._INDEX_PATH

    assert index_path.is_file()
    assert index_path.name == "index.html"
    assert index_path.parent.name == "ui"
    assert palimpsesto.ui.__doc__
    assert client.get("/ui").text == index_path.read_text(encoding="utf-8")


def test_ui_is_not_in_openapi_schema() -> None:
    paths = main_module.app.openapi()["paths"]

    assert "/ui" not in paths
    assert "/ui/" not in paths

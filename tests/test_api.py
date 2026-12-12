"""Tests for API endpoints.

Hermetic via a functional fake session (queued execute() results), so
every assertion pins the EXACT status code -- accepting 500 as success
made these tests vacuous coverage theatre.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from palimpsesto import __version__
from palimpsesto.api.main import app

NOW = datetime(2025, 1, 1, tzinfo=UTC)


class _FakeResult:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value

    def scalar(self) -> Any:
        return self.value

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> Any:
        return self.value if isinstance(self.value, list) else []

    def fetchall(self) -> Any:
        return self.value if isinstance(self.value, list) else []


class _SavepointCM:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeSession:
    """Queued-results session: tests queue one result per execute()."""

    def __init__(self) -> None:
        self.results: list[Any] = []
        self.added: list[Any] = []
        self.info: dict[str, Any] = {}

    async def execute(self, *_a: Any, **_k: Any) -> _FakeResult:
        return _FakeResult(self.results.pop(0))

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def begin_nested(self) -> _SavepointCM:
        return _SavepointCM()

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = 1
        if getattr(obj, "created_at", None) is None:
            obj.created_at = NOW
        if getattr(obj, "updated_at", None) is None:
            obj.updated_at = NOW

    async def delete(self, obj: Any) -> None:
        return None


@pytest.fixture
def client() -> Any:
    """Test client over a functional fake session (queue via .fake_session)."""
    from palimpsesto.db.session import get_db

    fake = _FakeSession()

    async def _db() -> Any:
        yield fake

    app.dependency_overrides[get_db] = _db
    test_client = TestClient(app, raise_server_exceptions=False)
    test_client.fake_session = fake  # type: ignore[attr-defined]
    yield test_client
    app.dependency_overrides.clear()


class TestHealthEndpoint:
    """Tests for health endpoint."""

    def test_health_endpoint(self, client: TestClient) -> None:
        """Test health endpoint returns correct response."""
        response = client.get("/health")

        # /health never fails the probe: always 200 (healthy or not).
        assert response.status_code == 200

    def test_root_endpoint(self, client: TestClient) -> None:
        """Test root endpoint returns correct response."""
        response = client.get("/")

        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Palimpsesto"
        assert data["version"] == __version__


class TestDocumentEndpoints:
    """Tests for document endpoints."""

    def test_list_documents_empty(self, client: TestClient) -> None:
        """Test listing documents when empty."""
        client.fake_session.results = [[]]  # type: ignore[attr-defined]
        response = client.get("/documents")

        assert response.status_code == 200
        assert response.json() == []

    def test_create_document(self, client: TestClient) -> None:
        """Test creating a document."""
        document_data = {
            "title": "Test Document",
            "source_uri": "https://example.com",
        }
        client.fake_session.results = [None]  # no existing title  # type: ignore[attr-defined]
        response = client.post("/documents", json=document_data)

        assert response.status_code == 200
        assert response.json()["title"] == "Test Document"

    def test_get_document_not_found(self, client: TestClient) -> None:
        """Test getting a document that doesn't exist."""
        client.fake_session.results = [None]  # type: ignore[attr-defined]
        response = client.get("/documents/999999")

        assert response.status_code == 404


class TestSearchEndpoints:
    """Tests for search endpoints."""

    def test_search_empty_query(self, client: TestClient) -> None:
        """Test search with empty query."""
        response = client.get("/search", params={"q": ""})

        # Should return 422 for validation error
        assert response.status_code == 422

    def test_search_with_query(self, client: TestClient) -> None:
        """Test search with valid query."""
        client.fake_session.results = [[]]  # type: ignore[attr-defined]
        response = client.get("/search", params={"q": "test"})

        assert response.status_code == 200
        assert response.json()["total"] == 0

    def test_search_with_as_of(self, client: TestClient) -> None:
        """Test search with as_of parameter."""
        client.fake_session.results = [[]]  # type: ignore[attr-defined]
        response = client.get(
            "/search",
            params={
                "q": "test",
                "as_of": "2025-03-01",
            },
        )

        assert response.status_code == 200
        assert response.json()["total"] == 0


class TestAskEndpoints:
    """Tests for ask endpoints."""

    def test_ask_empty_question(self, client: TestClient) -> None:
        """Test ask with empty question."""
        response = client.post("/ask", json={"question": ""})

        # Should return 422 for validation error
        assert response.status_code == 422

    def test_ask_with_question(self, client: TestClient) -> None:
        """Test ask with valid question."""
        request_data = {
            "question": "How many vacation days?",
            "as_of": "2025-03-01",
        }
        client.fake_session.results = [[]]  # type: ignore[attr-defined]
        response = client.post("/ask", json=request_data)

        assert response.status_code == 200
        assert response.json()["confidence"] == "no_evidence"


class TestDiffEndpoints:
    """Tests for diff endpoints."""

    def test_diff_nonexistent_document(self, client: TestClient) -> None:
        """Test diff with nonexistent document."""
        client.fake_session.results = [None, None]  # type: ignore[attr-defined]
        response = client.get(
            "/diff",
            params={
                "doc": 999999,
                "from_version": 1,
                "to_version": 2,
            },
        )

        assert response.status_code == 404


class TestContradictionEndpoints:
    """Tests for contradiction endpoints."""

    def test_list_contradictions_empty(self, client: TestClient) -> None:
        """Test listing contradictions when empty."""
        client.fake_session.results = [0, []]  # count, page  # type: ignore[attr-defined]
        response = client.get("/contradictions")

        assert response.status_code == 200
        assert response.json() == {"contradictions": [], "total": 0}

    def test_list_contradictions_with_status(self, client: TestClient) -> None:
        """Test listing contradictions with status filter."""
        client.fake_session.results = [0, []]  # type: ignore[attr-defined]
        response = client.get("/contradictions", params={"status": "pendente"})

        assert response.status_code == 200
        assert response.json()["total"] == 0

    def test_list_contradictions_invalid_status(self, client: TestClient) -> None:
        """Test listing contradictions with invalid status."""
        response = client.get("/contradictions", params={"status": "invalid"})

        # Invalid status is a clean 400 (no DB round-trip needed).
        assert response.status_code == 400


class TestSupersedesEndpoints:
    """Tests for supersedes endpoints."""

    def test_get_supersedes_suggestions(self, client: TestClient) -> None:
        """Test getting supersedes suggestions."""
        client.fake_session.results = [[]]  # no documents  # type: ignore[attr-defined]
        response = client.get("/supersedes/suggestions")

        assert response.status_code == 200
        assert response.json()["total"] == 0

    def test_get_supersedes_suggestions_with_document_id(self, client: TestClient) -> None:
        """Test getting supersedes suggestions for specific document."""
        client.fake_session.results = [None]  # type: ignore[attr-defined]
        response = client.get(
            "/supersedes/suggestions",
            params={"document_id": 999999},
        )

        assert response.status_code == 404


class TestAskErrorDisclosure:
    """Internal error details must never reach the client."""

    def test_ask_does_not_leak_exception_text(self, client: TestClient, monkeypatch) -> None:
        import palimpsesto.api.routes.ask as ask_module

        secret = "SECRET_INTERNAL_DETAIL_123"

        class _Boom:
            def __init__(self, *a, **k) -> None:
                raise RuntimeError(secret)

        monkeypatch.setattr(ask_module, "TemporalRetriever", _Boom)
        response = client.post("/ask", json={"question": "Qual o prazo?", "as_of": "2025-03-01"})
        assert response.status_code == 200
        body = response.text
        assert secret not in body
        assert "internal_error" in body


class TestReadiness:
    """Readiness must be 503 without DB and 200 with DB."""

    def test_ready_503_without_database(self, client: TestClient, monkeypatch) -> None:
        import palimpsesto.api.main as main_module

        class _Boom:
            def __init__(self, *a, **k) -> None:
                raise RuntimeError("db down")

        monkeypatch.setattr(main_module.db, "session", lambda *a, **k: _Boom())
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json()["status"] == "not_ready"
        assert "db down" not in response.text  # no internal detail leaked

    def test_ready_200_with_database(self, client: TestClient, monkeypatch) -> None:
        import palimpsesto.api.main as main_module

        class _Sess:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a) -> bool:
                return False

            async def execute(self, *a, **k) -> None:
                return None

        monkeypatch.setattr(main_module.db, "session", lambda *a, **k: _Sess())
        response = client.get("/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ready", "database": "connected"}

    def test_health_does_not_leak_exception(self, client: TestClient, monkeypatch) -> None:
        import palimpsesto.api.main as main_module

        class _Boom:
            def __init__(self, *a, **k) -> None:
                raise RuntimeError("SECRET_DB_DETAIL")

        monkeypatch.setattr(main_module.db, "session", lambda *a, **k: _Boom())
        response = client.get("/health")
        assert response.status_code == 200
        assert "SECRET_DB_DETAIL" not in response.text


class TestLifespan:
    """Startup/shutdown must close the DB even when cancelled."""

    def test_shutdown_closes_db(self, monkeypatch) -> None:
        import palimpsesto.api.main as main_module

        closed: list[bool] = []

        class _Sess:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a) -> bool:
                return False

            async def execute(self, *a, **k) -> None:
                return None

        class _DB:
            def session(self, *a, **k) -> _Sess:
                return _Sess()

            async def close(self) -> None:
                closed.append(True)

        monkeypatch.setattr(main_module, "db", _DB())
        with TestClient(main_module.app) as client:
            assert client.get("/health").status_code == 200
        assert closed == [True]


class TestMetricsEndpoint:
    """``/metrics`` exposition gate and optional metrics API key."""

    def test_metrics_disabled_is_404(self, client: TestClient, monkeypatch) -> None:
        import palimpsesto.api.main as main_module

        monkeypatch.setattr(main_module.settings, "metrics_enabled", False)
        monkeypatch.setattr(main_module.settings, "metrics_api_key", None)
        assert client.get("/metrics").status_code == 404

    def test_metrics_enabled_without_key_is_open(self, client: TestClient, monkeypatch) -> None:
        import palimpsesto.api.main as main_module

        monkeypatch.setattr(main_module.settings, "metrics_enabled", True)
        monkeypatch.setattr(main_module.settings, "metrics_api_key", None)
        response = client.get("/metrics")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")

    def test_metrics_with_key_requires_credential(self, client: TestClient, monkeypatch) -> None:
        import palimpsesto.api.main as main_module

        monkeypatch.setattr(main_module.settings, "metrics_enabled", True)
        monkeypatch.setattr(main_module.settings, "metrics_api_key", "metrics-secret")

        missing = client.get("/metrics")
        assert missing.status_code == 401
        assert missing.headers.get("www-authenticate") == "Bearer"

        wrong = client.get("/metrics", headers={"X-API-Key": "wrong"})
        assert wrong.status_code == 401
        assert wrong.headers.get("www-authenticate") == "Bearer"

        wrong_bearer = client.get("/metrics", headers={"Authorization": "Bearer wrong"})
        assert wrong_bearer.status_code == 401

    def test_metrics_with_key_accepts_bearer_and_header(
        self, client: TestClient, monkeypatch
    ) -> None:
        import palimpsesto.api.main as main_module

        monkeypatch.setattr(main_module.settings, "metrics_enabled", True)
        monkeypatch.setattr(main_module.settings, "metrics_api_key", "metrics-secret")

        assert (
            client.get("/metrics", headers={"Authorization": "Bearer metrics-secret"}).status_code
            == 200
        )
        assert client.get("/metrics", headers={"X-API-Key": "metrics-secret"}).status_code == 200


class TestKnownAsOfValidation:
    """Knowledge-time input is fail-safe: naive or future values are 422."""

    def test_search_rejects_future(self, client: TestClient) -> None:
        from datetime import UTC, datetime, timedelta

        future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        assert client.get("/search", params={"q": "x", "known_as_of": future}).status_code == 422

    def test_search_rejects_naive(self, client: TestClient) -> None:
        response = client.get("/search", params={"q": "x", "known_as_of": "2024-01-01T00:00:00"})
        assert response.status_code == 422

    def test_ask_rejects_future(self, client: TestClient) -> None:
        from datetime import UTC, datetime, timedelta

        future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        assert client.post("/ask", json={"question": "x", "known_as_of": future}).status_code == 422

    def test_ask_rejects_naive(self, client: TestClient) -> None:
        response = client.post("/ask", json={"question": "x", "known_as_of": "2024-01-01T00:00:00"})
        assert response.status_code == 422

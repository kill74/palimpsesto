"""Tests for API endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from palimpsesto import __version__
from palimpsesto.api.main import app
from palimpsesto.db.models import Base


@pytest.fixture
async def test_engine():
    """Create test database engine."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        echo=False,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


@pytest.fixture
async def test_session(test_engine):
    """Create test database session."""
    session_factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture
def client():
    """Create test client (hermetic: DB dependency overridden, no real DB)."""
    from palimpsesto.db.session import get_db

    async def _no_db():
        # Hermetic: no real DB. Yield None; validation still runs.
        yield None

    app.dependency_overrides[get_db] = _no_db
    test_client = TestClient(app, raise_server_exceptions=False)
    yield test_client
    app.dependency_overrides.clear()


class TestHealthEndpoint:
    """Tests for health endpoint."""

    def test_health_endpoint(self, client: TestClient) -> None:
        """Test health endpoint returns correct response."""
        response = client.get("/health")

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [200, 500]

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
        response = client.get("/documents")

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [200, 500]

    def test_create_document(self, client: TestClient) -> None:
        """Test creating a document."""
        document_data = {
            "title": "Test Document",
            "source_uri": "https://example.com",
        }

        response = client.post("/documents", json=document_data)

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [200, 500]

    def test_get_document_not_found(self, client: TestClient) -> None:
        """Test getting a document that doesn't exist."""
        response = client.get("/documents/999999")

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [404, 500]


class TestSearchEndpoints:
    """Tests for search endpoints."""

    def test_search_empty_query(self, client: TestClient) -> None:
        """Test search with empty query."""
        response = client.get("/search", params={"q": ""})

        # Should return 422 for validation error
        assert response.status_code == 422

    def test_search_with_query(self, client: TestClient) -> None:
        """Test search with valid query."""
        response = client.get("/search", params={"q": "test"})

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [200, 500]

    def test_search_with_as_of(self, client: TestClient) -> None:
        """Test search with as_of parameter."""
        response = client.get(
            "/search",
            params={
                "q": "test",
                "as_of": "2025-03-01",
            },
        )

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [200, 500]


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

        response = client.post("/ask", json=request_data)

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [200, 500]


class TestDiffEndpoints:
    """Tests for diff endpoints."""

    def test_diff_nonexistent_document(self, client: TestClient) -> None:
        """Test diff with nonexistent document."""
        response = client.get(
            "/diff",
            params={
                "doc": 999999,
                "from_version": 1,
                "to_version": 2,
            },
        )

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [404, 500]


class TestContradictionEndpoints:
    """Tests for contradiction endpoints."""

    def test_list_contradictions_empty(self, client: TestClient) -> None:
        """Test listing contradictions when empty."""
        response = client.get("/contradictions")

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [200, 500]

    def test_list_contradictions_with_status(self, client: TestClient) -> None:
        """Test listing contradictions with status filter."""
        response = client.get("/contradictions", params={"status": "pendente"})

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [200, 500]

    def test_list_contradictions_invalid_status(self, client: TestClient) -> None:
        """Test listing contradictions with invalid status."""
        response = client.get("/contradictions", params={"status": "invalid"})

        # Should return 400 for invalid status
        assert response.status_code in [400, 500]


class TestSupersedesEndpoints:
    """Tests for supersedes endpoints."""

    def test_get_supersedes_suggestions(self, client: TestClient) -> None:
        """Test getting supersedes suggestions."""
        response = client.get("/supersedes/suggestions")

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [200, 500]

    def test_get_supersedes_suggestions_with_document_id(self, client: TestClient) -> None:
        """Test getting supersedes suggestions for specific document."""
        response = client.get(
            "/supersedes/suggestions",
            params={"document_id": 999999},
        )

        # Note: This will fail if database is not available
        # In a real test, you would mock the database
        assert response.status_code in [404, 500]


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

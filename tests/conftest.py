"""Test configuration and fixtures."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from datetime import date
from pathlib import Path
from typing import Any, NoReturn

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from palimpsesto.db.models import Base


def skip_or_fail_db(reason: str) -> NoReturn:
    """Skip an integration test, or FAIL it when a DB is required.

    CI sets ``PALIMPSESTO_REQUIRE_DB=1`` for the integration step: a
    wrong credential, missing migration or broken seed must fail the
    job, never silently skip the whole suite green. Local runs keep
    the friendly skip.
    """
    if os.environ.get("PALIMPSESTO_REQUIRE_DB"):
        pytest.fail(f"required database unavailable: {reason}")
    pytest.skip(reason)


@pytest_asyncio.fixture
async def engine() -> AsyncGenerator[AsyncEngine, None]:
    """Create an in-memory SQLite engine for testing."""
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


@pytest_asyncio.fixture
async def session(engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """Create a database session for testing."""
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture
def sample_document() -> dict[str, Any]:
    """Sample document data for testing."""
    return {
        "title": "Regulamento de Férias",
        "source_uri": "https://example.com/ferias",
    }


@pytest.fixture
def sample_version() -> dict[str, Any]:
    """Sample version data for testing."""
    return {
        "version_no": 1,
        "valid_from": date(2023, 1, 1),
        "valid_to": date(2024, 8, 31),
    }


@pytest.fixture
def sample_text() -> str:
    """Sample text for testing."""
    return """# Regulamento de Férias

## Secção 1: Direito a Férias

Todo o trabalhador tem direito a férias anuais remuneradas.
O período de férias corresponde a 22 dias úteis por ano civil.

## Secção 2: Marcação

As férias devem ser marcadas com pelo menos 30 dias de antecedência.
"""


@pytest.fixture
def tmp_doc_path(tmp_path: Path) -> Path:
    """Create a temporary document file for testing."""
    doc_content = """# Regulamento de Férias

## Secção 1: Direito a Férias

Todo o trabalhador tem direito a férias anuais remuneradas.
O período de férias corresponde a 22 dias úteis por ano civil.
"""
    doc_path = tmp_path / "ferias.md"
    doc_path.write_text(doc_content)
    return doc_path


@pytest_asyncio.fixture(autouse=True)
async def _dispose_shared_db_pool() -> AsyncGenerator[None, None]:
    """Dispose the global `db` engine pool after each test.

    asyncpg connections are bound to the event loop that created them; a
    pooled connection left by a finished test (TestClient's short-lived
    portal loop, or a CLI command's `asyncio.run`) would poison the next
    test with "Future attached to a different loop" / "Event loop is
    closed". Disposing per test starts every test from a clean pool.
    """
    yield
    from palimpsesto.db.session import db

    await db.close()

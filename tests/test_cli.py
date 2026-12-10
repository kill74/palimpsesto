"""Tests for CLI commands."""

from __future__ import annotations

import socket
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from typer.testing import CliRunner

from palimpsesto.cli.main import app
from palimpsesto.config import settings


def _db_available() -> bool:
    """True when the configured Postgres accepts TCP connections."""
    try:
        parts = urlsplit(settings.database_url)
        host = parts.hostname or "localhost"
        port = parts.port or 5432
        with socket.create_connection((host, port), timeout=1):
            return True
    except (OSError, ValueError):
        return False


# Evaluated once at collection: DB-backed commands run when Postgres is reachable.
_DB_AVAILABLE = _db_available()


@pytest.fixture
def runner() -> CliRunner:
    """Create CLI test runner."""
    return CliRunner()


class TestCLI:
    """Tests for CLI commands."""

    def test_help(self, runner: CliRunner) -> None:
        """Test help command."""
        result = runner.invoke(app, ["--help"])

        assert result.exit_code == 0
        assert "palimpsesto" in result.output
        assert "memória temporal" in result.output

    def test_ingest_help(self, runner: CliRunner) -> None:
        """Test ingest command help."""
        result = runner.invoke(app, ["ingest", "--help"])

        assert result.exit_code == 0
        assert "Ingest" in result.output

    def test_ask_help(self, runner: CliRunner) -> None:
        """Test ask command help."""
        result = runner.invoke(app, ["ask", "--help"])

        assert result.exit_code == 0
        assert "Ask" in result.output

    def test_search_help(self, runner: CliRunner) -> None:
        """Test search command help."""
        result = runner.invoke(app, ["search", "--help"])

        assert result.exit_code == 0
        assert "Search" in result.output

    def test_diff_help(self, runner: CliRunner) -> None:
        """Test diff command help."""
        result = runner.invoke(app, ["diff", "--help"])

        assert result.exit_code == 0
        assert "Compare two versions of a document" in result.output

    def test_contradictions_help(self, runner: CliRunner) -> None:
        """Test contradictions command help."""
        result = runner.invoke(app, ["contradictions", "--help"])

        assert result.exit_code == 0
        assert "List contradictions or confirm/reject one by ID" in result.output

    def test_health_help(self, runner: CliRunner) -> None:
        """Test health command help."""
        result = runner.invoke(app, ["health", "--help"])

        assert result.exit_code == 0
        assert "Probe the database" in result.output

    def test_ingest_missing_arguments(self, runner: CliRunner) -> None:
        """Test ingest with missing arguments."""
        result = runner.invoke(app, ["ingest"])

        # Should fail due to missing required arguments
        assert result.exit_code != 0

    def test_ask_missing_question(self, runner: CliRunner) -> None:
        """Test ask with missing question."""
        result = runner.invoke(app, ["ask"])

        # Should fail due to missing required argument
        assert result.exit_code != 0

    def test_search_missing_query(self, runner: CliRunner) -> None:
        """Test search with missing query."""
        result = runner.invoke(app, ["search"])

        # Should fail due to missing required argument
        assert result.exit_code != 0

    def test_diff_missing_arguments(self, runner: CliRunner) -> None:
        """Test diff with missing arguments."""
        result = runner.invoke(app, ["diff"])

        # Should fail due to missing required arguments
        assert result.exit_code != 0

    def test_contradictions_missing_action(self, runner: CliRunner) -> None:
        """Test contradictions with missing action."""
        result = runner.invoke(app, ["contradictions"])

        # Should fail due to missing required argument
        assert result.exit_code != 0

    @pytest.mark.skipif(
        not _DB_AVAILABLE,
        reason="Requires database connection",
    )
    def test_health_command(self, runner: CliRunner) -> None:
        """Test health command."""
        result = runner.invoke(app, ["health"])

        assert result.exit_code == 0

    def test_health_command_fails_when_select1_fails(self, runner: CliRunner) -> None:
        """CLI health must NOT silently pass when `SELECT 1` fails.

        Regression for pre-existing silent-success (`except...print` + exit 0)
        AND WP1 RLS `_bind_rls_tenant` / asyncpg errors at `db.session()`
        __aenter__ (outside the try). No `# type: ignore` silencing needed
        (tests are not type-checked); restores the original in `finally`.
        """
        from contextlib import asynccontextmanager

        class _BoomSession:
            async def execute(self, *args: object, **kwargs: object) -> None:
                raise RuntimeError("SELECT 1 failed")

        @asynccontextmanager
        async def _boom_session(*args: object, **kwargs: object):
            yield _BoomSession()

        from palimpsesto.cli import main as cli_main

        original = cli_main.db.session
        cli_main.db.session = _boom_session
        try:
            result = runner.invoke(app, ["health"])
        finally:
            cli_main.db.session = original
        assert result.exit_code != 0

    @pytest.mark.skipif(
        not _DB_AVAILABLE,
        reason="Requires database connection",
    )
    def test_ingest_command(self, runner: CliRunner, tmp_path: Path) -> None:
        """Test ingest command."""
        # Create a test file
        test_file = tmp_path / "test.md"
        test_file.write_text("# Test\n\nContent")

        result = runner.invoke(
            app,
            [
                "ingest",
                str(test_file),
                "--doc",
                "Test Document",
                "--valid-from",
                "2024-01-01",
            ],
        )

        assert result.exit_code == 0

    @pytest.mark.skipif(
        not _DB_AVAILABLE,
        reason="Requires database connection",
    )
    def test_ask_command(self, runner: CliRunner) -> None:
        """Test ask command."""
        result = runner.invoke(
            app,
            ["ask", "What is the vacation policy?", "--as-of", "2025-03-01"],
        )

        assert result.exit_code == 0


def test_sync_sharepoint_without_token_exits_2(runner: CliRunner, monkeypatch) -> None:
    """No Graph token: the command does nothing and says so (exit 2)."""
    monkeypatch.delenv("PALIMPSESTO_GRAPH_TOKEN", raising=False)
    result = runner.invoke(app, ["sync", "sharepoint", "--site-id", "s", "--drive-id", "d"])
    assert result.exit_code == 2
    assert "PALIMPSESTO_GRAPH_TOKEN" in result.output

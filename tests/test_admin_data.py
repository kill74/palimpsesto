"""Admin data-lifecycle API routes and CLI (lifecycle logic is integration-tested)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from palimpsesto.api.routes import admin_data
from palimpsesto.cli import main as cli_main
from palimpsesto.cli.main import app


class _CM:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _FakeDB:
    def session(self, *_a: Any, **_k: Any) -> _CM:
        return _CM()


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


# ---------------- API route bodies ----------------


async def test_erase_route_dry_run(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, Any] = {}

    async def _fake_erase(session: Any, tenant: str, **kwargs: Any) -> dict[str, Any]:
        calls.update(tenant=tenant, **kwargs)
        return {"dry_run": True, "tenant": tenant}

    monkeypatch.setattr(admin_data.data_lifecycle, "erase_tenant", _fake_erase)
    result = await admin_data.erase_data(admin_data.EraseRequest(tenant="t1"), db=None)  # type: ignore[arg-type]
    assert result == {"dry_run": True, "tenant": "t1"}
    assert calls["dry_run"] is True  # safe default
    assert calls["actor"] == "api:admin"


async def test_export_route_streams_and_manifest(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_export(_session: Any, tenant: str, handle: Any) -> dict[str, Any]:
        handle.write('{"table": "documents"}\n')
        return {"tenant": tenant, "rows": 1, "sha256": "x"}

    monkeypatch.setattr(admin_data.data_lifecycle, "export_tenant", _fake_export)
    response = await admin_data.export_data(admin_data.ExportRequest(tenant="t1"), db=None)  # type: ignore[arg-type]
    chunks = [chunk async for chunk in response.body_iterator]
    assert b"documents" in b"".join(chunks)
    assert "t1" in response.headers["X-Palimpsesto-Manifest"]


# ---------------- CLI ----------------


def test_cli_erase_dry_run(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_main, "db", _FakeDB())

    async def _fake_erase(_session: Any, tenant: str, **_kw: Any) -> dict[str, Any]:
        return {"dry_run": True, "tenant": tenant}

    monkeypatch.setattr("palimpsesto.data_lifecycle.erase_tenant", _fake_erase)
    result = runner.invoke(app, ["data", "erase", "--tenant", "t1"])
    assert result.exit_code == 0, result.output
    assert "dry_run" in result.output


def test_cli_erase_apply_without_confirm_exits_1(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_main, "db", _FakeDB())

    async def _real_erase(_session: Any, tenant: str, **kwargs: Any) -> dict[str, Any]:
        if not kwargs["dry_run"] and kwargs.get("confirm") != f"ERASE {tenant}":
            raise ValueError(f"confirmation token required: 'ERASE {tenant}'")
        return {"applied": True}

    monkeypatch.setattr("palimpsesto.data_lifecycle.erase_tenant", _real_erase)
    result = runner.invoke(app, ["data", "erase", "--tenant", "t1", "--apply"])
    assert result.exit_code == 1
    assert "confirmation token" in result.output


def test_cli_export(runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(cli_main, "db", _FakeDB())

    async def _fake_export(_session: Any, tenant: str, handle: Any) -> dict[str, Any]:
        handle.write("line\n")
        return {"tenant": tenant, "rows": 1}

    monkeypatch.setattr("palimpsesto.data_lifecycle.export_tenant", _fake_export)
    out = tmp_path / "export.jsonl"
    result = runner.invoke(app, ["data", "export", "--tenant", "t1", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert out.read_text(encoding="utf-8") == "line\n"


def test_cli_retention_dry_run(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_main, "db", _FakeDB())

    async def _fake_retention(_session: Any, tenant: str, days: int, **_kw: Any) -> dict[str, Any]:
        return {"dry_run": True, "tenant": tenant, "older_than_days": days}

    monkeypatch.setattr("palimpsesto.data_lifecycle.apply_retention", _fake_retention)
    result = runner.invoke(app, ["data", "retention", "--tenant", "t1", "--older-than-days", "30"])
    assert result.exit_code == 0, result.output
    assert "dry_run" in result.output

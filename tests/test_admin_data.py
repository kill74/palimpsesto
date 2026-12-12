"""Admin data-lifecycle API routes and CLI (lifecycle logic is integration-tested)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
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


def _http_request(principal: Any = None) -> Any:
    if principal is None:
        principal = SimpleNamespace(tenant_id="t1", subject="tester")
    return SimpleNamespace(state=SimpleNamespace(principal=principal))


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
    result = await admin_data.erase_data(
        admin_data.EraseRequest(tenant="t1"), _http_request(), db=None
    )  # type: ignore[arg-type]
    assert result == {"dry_run": True, "tenant": "t1"}
    assert calls["dry_run"] is True  # safe default
    assert calls["actor"] == "api:admin"


async def test_export_route_streams_and_manifest(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_export(_session: Any, tenant: str, handle: Any) -> dict[str, Any]:
        handle.write('{"table": "documents"}\n')
        return {"tenant": tenant, "rows": 1, "sha256": "x"}

    monkeypatch.setattr(admin_data.data_lifecycle, "export_tenant", _fake_export)

    async def _fake_audit(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(admin_data.data_lifecycle, "write_audit", _fake_audit)
    committed: list[bool] = []

    async def _commit() -> None:
        committed.append(True)

    response = await admin_data.export_data(
        admin_data.ExportRequest(tenant="t1"),
        _http_request(),
        db=SimpleNamespace(commit=_commit),  # type: ignore[arg-type]
    )
    assert committed == [True]  # transaction ended before streaming starts
    chunks = [chunk async for chunk in response.body_iterator]
    assert b"documents" in b"".join(chunks)
    assert "t1" in response.headers["X-Palimpsesto-Manifest"]


async def test_erase_route_bad_confirm_is_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """A wrong confirmation token is a client error (400), never a bare 500."""
    from fastapi import HTTPException

    async def _fake_erase(_session: Any, tenant: str, **_kw: Any) -> dict[str, Any]:
        raise ValueError(f"confirmation token required: 'ERASE {tenant}'")

    monkeypatch.setattr(admin_data.data_lifecycle, "erase_tenant", _fake_erase)
    with pytest.raises(HTTPException) as excinfo:
        await admin_data.erase_data(
            admin_data.EraseRequest(tenant="t1", dry_run=False, confirm="wrong"),
            _http_request(),
            db=None,  # type: ignore[arg-type]
        )
    assert excinfo.value.status_code == 400


async def test_admin_tenant_mismatch_forbidden_in_oidc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OIDC tenant-B admin must not name tenant-A in admin data operations."""
    from fastapi import HTTPException

    from palimpsesto.config import settings

    monkeypatch.setattr(settings, "auth_mode", "oidc")
    principal = SimpleNamespace(tenant_id="tenant-b", subject="admin-b")
    with pytest.raises(HTTPException) as excinfo:
        admin_data._enforce_tenant(_http_request(principal), "tenant-a")
    assert excinfo.value.status_code == 403
    # Own tenant passes and attributes the audit actor to the real subject.
    assert admin_data._enforce_tenant(_http_request(principal), "tenant-b") == "admin-b"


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

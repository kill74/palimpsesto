"""Admin SharePoint sync route (thin wrapper; sync logic tested separately)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from palimpsesto.api.rbac import Role, required_role
from palimpsesto.api.routes import admin_sharepoint


class _FakeDB:
    """Records commits; the route only needs commit()."""

    def __init__(self) -> None:
        self.committed = 0

    async def commit(self) -> None:
        """Count a commit."""
        self.committed += 1

    async def rollback(self) -> None:
        """No-op rollback (failure-audit path)."""
        return


def _http_request() -> Any:
    principal = SimpleNamespace(tenant_id="t1", subject="tester")
    return SimpleNamespace(state=SimpleNamespace(principal=principal))


async def test_sync_without_credentials_is_503_and_audited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No Graph token: 503, an audit entry, and no fake success."""
    monkeypatch.delenv("PALIMPSESTO_GRAPH_TOKEN", raising=False)
    audited: dict[str, Any] = {}

    async def _fake_audit(_session: Any, **kwargs: Any) -> None:
        audited.update(kwargs)

    monkeypatch.setattr(admin_sharepoint, "write_audit", _fake_audit)
    db = _FakeDB()
    request = admin_sharepoint.SharePointSyncRequest(tenant="t1", site_id="s", drive_id="d")
    with pytest.raises(HTTPException) as exc:
        await admin_sharepoint.trigger_sync(request, _http_request(), db=db)  # type: ignore[arg-type]
    assert exc.value.status_code == 503
    assert audited["action"] == "sharepoint_sync"
    assert audited["tenant"] == "t1" and audited["scope"] == "s/d"
    assert db.committed == 1


def test_sync_route_requires_admin() -> None:
    """The trigger is admin-only (RBAC table, fail-closed)."""
    assert required_role("POST", "/admin/sharepoint/sync") is Role.ADMIN


async def test_sync_success_path_returns_real_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a token the route delegates to the sync and audits real counts."""
    import palimpsesto.connectors.graph as graph_module
    import palimpsesto.connectors.sharepoint as sharepoint_module
    import palimpsesto.ingest.pipeline as pipeline_module
    import palimpsesto.ingest.sharepoint_sync as sync_module
    from palimpsesto.ingest.sharepoint_sync import SyncReport

    monkeypatch.setenv("PALIMPSESTO_GRAPH_TOKEN", "t")
    audited: dict[str, Any] = {}

    async def _fake_audit(_session: Any, **kwargs: Any) -> None:
        audited.update(kwargs)

    class _FakeGraph:
        def __init__(self, _token: str) -> None:
            pass

        async def __aenter__(self) -> _FakeGraph:
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def get_bytes(self, url: str) -> bytes:
            assert url.startswith("https://graph.microsoft.com/")
            return b"conteudo"

    class _FakeSource:
        base_url = "https://graph.microsoft.com/v1.0/sites/s/drives/d"

        def __init__(self, _client: Any, *, site_id: str, drive_id: str, tenant_id: str) -> None:
            self.tenant_id = tenant_id

    class _FakeState:
        def __init__(self, _db: Any) -> None:
            pass

    class _FakePipeline:
        def __init__(self, _db: Any) -> None:
            pass

    async def _fake_sync(
        source: Any, _state: Any, _pipeline: Any, fetch: Any, *, dry_run: bool
    ) -> SyncReport:
        from types import SimpleNamespace

        await fetch(SimpleNamespace(item_id="i1"), SimpleNamespace(version_id="v1"))
        return SyncReport(
            tenant_id=source.tenant_id,
            drive_id="d",
            dry_run=dry_run,
            items=1,
            versions=1,
            ingested=1,
        )

    monkeypatch.setattr(admin_sharepoint, "write_audit", _fake_audit)
    monkeypatch.setattr(graph_module, "GraphClient", _FakeGraph)
    monkeypatch.setattr(sharepoint_module, "DbSyncState", _FakeState)
    monkeypatch.setattr(sharepoint_module, "SharePointDeltaSource", _FakeSource)
    monkeypatch.setattr(pipeline_module, "IngestionPipeline", _FakePipeline)
    monkeypatch.setattr(sync_module, "sync_sharepoint", _fake_sync)

    db = _FakeDB()
    request = admin_sharepoint.SharePointSyncRequest(tenant="t1", site_id="s", drive_id="d")
    result = await admin_sharepoint.trigger_sync(request, _http_request(), db=db)  # type: ignore[arg-type]
    assert result["ingested"] == 1 and result["dry_run"] is True
    assert audited["counts"]["ingested"] == 1
    assert db.committed == 1

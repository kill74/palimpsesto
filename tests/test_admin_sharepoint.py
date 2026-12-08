"""Admin SharePoint sync route (thin wrapper; sync logic tested separately)."""

from __future__ import annotations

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
        await admin_sharepoint.trigger_sync(request, db=db)  # type: ignore[arg-type]
    assert exc.value.status_code == 503
    assert audited["action"] == "sharepoint_sync"
    assert audited["tenant"] == "t1" and audited["scope"] == "s/d"
    assert db.committed == 1


def test_sync_route_requires_admin() -> None:
    """The trigger is admin-only (RBAC table, fail-closed)."""
    assert required_role("POST", "/admin/sharepoint/sync") is Role.ADMIN

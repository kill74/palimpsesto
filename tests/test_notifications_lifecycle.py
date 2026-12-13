"""Lifecycle webhooks + audit for version revoke/reactivate (pipeline).

Pins the pipeline contract added with the temporal UI work:

* ``revoke_version``/``reactivate_version`` flush the status, then append
  an audit row (``version.revoked``/``version.reactivated``, actor param,
  scope ``document:<id>/version:<id>``, counts ``{"versions": 1}``) and
  send the matching best-effort webhook with
  ``{version_id, document_id, version_no, status, from_status}``.
* Audit is compliance machinery (``data_lifecycle`` pattern): an audit
  failure propagates and the webhook is not sent, so the caller's
  transaction rolls the transition back instead of announcing it.
* ``notify`` itself stays fire-and-forget for the two new event types
  (respx-mocked transport, following ``tests/test_notifications.py``).
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.config import settings
from palimpsesto.db.models import (
    AuditLog,
    Document,
    DocumentVersion,
    VersionStatus,
)
from palimpsesto.ingest.pipeline import IngestionPipeline
from palimpsesto.notifications import (
    VERSION_REACTIVATED,
    VERSION_REVOKED,
    notify,
)

HOOK = "https://hooks.example.test/palimpsesto"


def _capture_notify(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """Replace the pipeline's webhook sender with a recording fake."""
    sent: list[tuple[str, dict[str, Any]]] = []

    async def _fake_notify(event_type: str, payload: dict[str, Any]) -> None:
        sent.append((event_type, dict(payload)))

    monkeypatch.setattr("palimpsesto.ingest.pipeline.notify", _fake_notify)
    return sent


async def _make_version(
    session: AsyncSession,
    *,
    status: VersionStatus,
    tenant_id: str = "default",
    valid_from: date = date(2024, 1, 1),
) -> tuple[Document, DocumentVersion]:
    """Insert one document + version under an explicit tenant (unscoped)."""
    document = Document(title="Regulamento", tenant_id=tenant_id)
    session.add(document)
    await session.flush()
    version = DocumentVersion(
        document_id=document.id,
        tenant_id=tenant_id,
        version_no=2,
        content_hash="a" * 64,
        valid_from=valid_from,
        valid_to=None,
        status=status,
        known_from=datetime(2024, 1, 1, tzinfo=UTC),
    )
    session.add(version)
    await session.flush()
    return document, version


class TestRevokeNotifyAudit:
    async def test_revoke_notifies_and_audits(
        self, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sent = _capture_notify(monkeypatch)
        document, version = await _make_version(session, status=VersionStatus.VIGENTE)

        await IngestionPipeline(session).revoke_version(version, actor="op-1")

        assert version.status == VersionStatus.REVOGADA
        assert sent == [
            (
                VERSION_REVOKED,
                {
                    "version_id": version.id,
                    "document_id": document.id,
                    "version_no": 2,
                    "status": "revogada",
                    "from_status": "vigente",
                },
            )
        ]
        audits = (await session.execute(select(AuditLog))).scalars().all()
        assert len(audits) == 1
        (audit,) = audits
        assert audit.action == "version.revoked"
        assert audit.actor == "op-1"
        assert audit.tenant_id == "default"
        assert audit.scope == f"document:{document.id}/version:{version.id}"
        assert audit.counts == {"versions": 1}

    async def test_revoke_default_actor_and_tenant_from_version(
        self, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _capture_notify(monkeypatch)
        _document, version = await _make_version(
            session, status=VersionStatus.AGENDADA, tenant_id="tenant-x"
        )

        await IngestionPipeline(session).revoke_version(version)

        (audit,) = (await session.execute(select(AuditLog))).scalars().all()
        assert audit.actor == "pipeline"
        assert audit.tenant_id == "tenant-x"

    async def test_reactivate_notifies_and_audits(
        self, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sent = _capture_notify(monkeypatch)
        document, version = await _make_version(session, status=VersionStatus.REVOGADA)

        await IngestionPipeline(session).reactivate_version(version, actor="op-2")

        assert version.status == VersionStatus.VIGENTE
        assert sent == [
            (
                VERSION_REACTIVATED,
                {
                    "version_id": version.id,
                    "document_id": document.id,
                    "version_no": 2,
                    "status": "vigente",
                    "from_status": "revogada",
                },
            )
        ]
        (audit,) = (await session.execute(select(AuditLog))).scalars().all()
        assert audit.action == "version.reactivated"
        assert audit.actor == "op-2"
        assert audit.scope == f"document:{document.id}/version:{version.id}"
        assert audit.counts == {"versions": 1}

    async def test_audit_failure_propagates_and_skips_notify(
        self, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sent = _capture_notify(monkeypatch)
        _document, version = await _make_version(session, status=VersionStatus.VIGENTE)

        async def _boom(*_a: Any, **_k: Any) -> Any:
            raise RuntimeError("audit store down")

        monkeypatch.setattr("palimpsesto.data_lifecycle.write_audit", _boom)
        with pytest.raises(RuntimeError, match="audit store down"):
            await IngestionPipeline(session).revoke_version(version)
        assert sent == []


class _FakeSession:
    """Minimal session: records adds, flush is a no-op (pre-flush row)."""

    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None


class TestTenantFallback:
    async def test_unset_tenant_falls_back_to_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sent = _capture_notify(monkeypatch)
        fake = _FakeSession()
        version = SimpleNamespace(
            id=7,
            document_id=11,
            version_no=2,
            tenant_id=None,
            status=VersionStatus.VIGENTE,
            valid_from=date(2024, 1, 1),
            valid_to=None,
        )

        await IngestionPipeline(fake).revoke_version(version)  # type: ignore[arg-type]

        (audit,) = fake.added
        assert isinstance(audit, AuditLog)
        assert audit.tenant_id == "default"
        assert sent[0][1]["status"] == "revogada"

    async def test_reactivate_unset_tenant_falls_back_to_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _capture_notify(monkeypatch)
        fake = _FakeSession()
        version = SimpleNamespace(
            id=8,
            document_id=11,
            version_no=3,
            tenant_id=None,
            status=VersionStatus.REVOGADA,
            valid_from=date(2099, 1, 1),
            valid_to=None,
        )

        await IngestionPipeline(fake).reactivate_version(version)  # type: ignore[arg-type]

        (audit,) = fake.added
        assert isinstance(audit, AuditLog)
        assert audit.tenant_id == "default"
        assert audit.action == "version.reactivated"


def _configure(monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> None:
    """Point the shared settings at a test webhook, with sane defaults."""
    values: dict[str, Any] = {
        "notification_webhook_url": HOOK,
        "notification_webhook_secret": "",
        "notification_webhook_timeout_s": 5.0,
        "notification_events": "",
    }
    values.update(overrides)
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)


@pytest.mark.asyncio
@respx.mock
async def test_notify_revoked_posts_lifecycle_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    """The revoked event is delivered with its lifecycle payload intact."""
    _configure(monkeypatch)
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))
    payload = {
        "version_id": 7,
        "document_id": 3,
        "version_no": 2,
        "status": "revogada",
        "from_status": "vigente",
    }

    await notify(VERSION_REVOKED, payload)

    assert route.called
    body = json.loads(route.calls.last.request.content)
    assert body["event"] == "version.revoked"
    assert body["payload"] == payload


@pytest.mark.asyncio
@respx.mock
async def test_notify_reactivated_respects_events_filter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A filter naming only revocations does not deliver reactivations."""
    _configure(monkeypatch, notification_events="version.revoked")
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))

    await notify(VERSION_REACTIVATED, {"version_id": 7})

    assert not route.called

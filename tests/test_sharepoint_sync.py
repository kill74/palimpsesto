"""Tests for the SharePoint -> ingest orchestration (no live tenant)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from palimpsesto.connectors.sharepoint import (
    DeltaPage,
    DriveItem,
    InMemorySyncState,
    SharePointVersion,
)
from palimpsesto.ingest.sharepoint_sync import sync_sharepoint

NOW = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)


def _item(item_id: str = "i1", *, deleted: bool = False) -> DriveItem:
    return DriveItem(
        item_id=item_id,
        name="doc.md",
        path="root/doc.md",
        e_tag="etag-1",
        content_hash="hash-1",
        last_modified=NOW,
        deleted=deleted,
    )


class FakeSource:
    """Minimal source: one delta page, one version per item."""

    def __init__(self, items: list[DriveItem], tenant_id: str = "tenant-a") -> None:
        self.page = DeltaPage(items=items, delta_token="https://graph.microsoft.com/delta?t=1")
        self.tenant_id = tenant_id
        self.drive_id = "d1"
        self.committed = 0
        self.delta_calls = 0

    async def delta(self, state: InMemorySyncState, *, commit: bool = True) -> DeltaPage:
        assert commit is False, "the sync must commit only after success"
        self.delta_calls += 1
        return self.page

    async def versions(self, item_id: str) -> list[SharePointVersion]:
        return [SharePointVersion(version_id="v1", last_modified=NOW, e_tag="e1")]

    async def commit(self, state: InMemorySyncState, page: DeltaPage) -> None:
        self.committed += 1
        if page.delta_token:
            await state.set_token(self.tenant_id, self.drive_id, page.delta_token)
        for item in page.items:
            if item.deleted:
                await state.remove_item_key(self.tenant_id, self.drive_id, item.item_id)
            else:
                await state.set_item_key(
                    self.tenant_id, self.drive_id, item.item_id, item.idempotency_key
                )


class FakePipeline:
    """Records ingest calls; optionally fails once."""

    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.fail = fail

    async def ingest_document(
        self,
        file_path: Path,
        title: str,
        valid_from: object,
        source_uri: str | None = None,
    ) -> object:
        if self.fail:
            raise RuntimeError("boom")
        self.calls.append((file_path.read_text(encoding="utf-8"), title, str(valid_from)))
        return object()


async def _fetch(item: DriveItem, version: SharePointVersion) -> bytes:
    return b"conteudo partilhado"


@pytest.mark.asyncio
async def test_dry_run_writes_nothing() -> None:
    source = FakeSource([_item()])
    state = InMemorySyncState()
    pipeline = FakePipeline()
    report = await sync_sharepoint(source, state, pipeline, _fetch, dry_run=True)
    assert report.items == 1 and report.versions == 1 and report.ingested == 0
    assert pipeline.calls == []
    assert await state.get_token("tenant-a", "d1") is None
    assert await state.get_item_key("tenant-a", "d1", "i1") is None
    assert source.committed == 0


@pytest.mark.asyncio
async def test_success_ingests_and_commits_after_processing() -> None:
    source = FakeSource([_item()])
    state = InMemorySyncState()
    pipeline = FakePipeline()
    report = await sync_sharepoint(source, state, pipeline, _fetch)
    assert report.ingested == 1
    assert pipeline.calls == [("conteudo partilhado", "root/doc.md", "2024-01-02")]
    assert await state.get_token("tenant-a", "d1") is not None
    assert await state.get_item_key("tenant-a", "d1", "i1") == "etag-1"
    assert source.committed == 1


@pytest.mark.asyncio
async def test_failure_does_not_commit_and_retry_redelivers() -> None:
    source = FakeSource([_item()])
    state = InMemorySyncState()
    with pytest.raises(RuntimeError, match="boom"):
        await sync_sharepoint(source, state, FakePipeline(fail=True), _fetch)
    assert await state.get_token("tenant-a", "d1") is None
    assert await state.get_item_key("tenant-a", "d1", "i1") is None
    assert source.committed == 0
    # retry: nothing was marked as done, so the item is processed again
    report = await sync_sharepoint(source, state, FakePipeline(), _fetch)
    assert report.ingested == 1 and source.delta_calls == 2


@pytest.mark.asyncio
async def test_deleted_item_removes_key_without_ingesting() -> None:
    state = InMemorySyncState()
    await state.set_item_key("tenant-a", "d1", "i1", "etag-1")
    source = FakeSource([_item(deleted=True)])
    pipeline = FakePipeline()
    report = await sync_sharepoint(source, state, pipeline, _fetch)
    assert report.deleted == 1 and report.versions == 0
    assert pipeline.calls == []
    assert await state.get_item_key("tenant-a", "d1", "i1") is None


@pytest.mark.asyncio
async def test_two_tenants_do_not_share_state() -> None:
    state = InMemorySyncState()
    await sync_sharepoint(FakeSource([_item()], "tenant-a"), state, FakePipeline(), _fetch)
    await sync_sharepoint(FakeSource([_item()], "tenant-b"), state, FakePipeline(), _fetch)
    assert await state.get_token("tenant-a", "d1")
    assert await state.get_token("tenant-b", "d1")
    assert await state.get_item_key("tenant-a", "d1", "i1") == "etag-1"
    assert await state.get_item_key("tenant-b", "d1", "i1") == "etag-1"

"""SharePoint/Graph connector tests with mocked Graph (no live tenant)."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
import respx

from palimpsesto.connectors.graph import GraphClient, GraphError, validate_graph_url
from palimpsesto.connectors.sharepoint import (
    DriveItem,
    InMemorySyncState,
    SharePointDeltaSource,
    SharePointVersion,
    _parse_dt,
    normalize_item,
)
from tests.conftest import skip_or_fail_db

BASE = "https://graph.microsoft.com/v1.0/sites/s1/drives/d1"
ITEM = {
    "id": "i1",
    "name": "doc.md",
    "eTag": "etag-1",
    "lastModifiedDateTime": "2024-01-02T03:04:05Z",
    "parentReference": {"path": "/drive/root:/politicas"},
    "file": {"hashes": {"sha256Hash": "abc"}},
}


def _client(token: str = "t") -> GraphClient:
    return GraphClient(token, backoff=0.0, max_retries=2)


def _source(client: GraphClient) -> SharePointDeltaSource:
    return SharePointDeltaSource(client, site_id="s1", drive_id="d1", tenant_id="tenant-a")


def test_validate_graph_url_allows_only_graph() -> None:
    assert validate_graph_url(f"{BASE}/root/delta")
    for bad in (
        "http://graph.microsoft.com/x",
        "https://evil.example/x",
        "https://graph.microsoft.com.evil/x",
    ):
        with pytest.raises(GraphError):
            validate_graph_url(bad)


def test_normalize_item_and_malformed() -> None:
    item = normalize_item(ITEM)
    assert item is not None
    assert item.item_id == "i1" and item.path == "drive/root:/politicas/doc.md"
    assert item.content_hash == "abc" and item.idempotency_key == "etag-1"
    assert normalize_item({"name": "no id"}) is None  # skipped, never crashes
    assert normalize_item({**ITEM, "deleted": {"state": "deleted"}}).deleted is True  # type: ignore[union-attr]


def test_parse_dt_handles_bad_values() -> None:
    assert _parse_dt("2024-01-02T03:04:05Z").tzinfo is not None
    assert _parse_dt("not-a-date").tzinfo is not None  # falls back to now(UTC)
    assert _parse_dt(None).tzinfo is not None


@pytest.mark.asyncio
@respx.mock
async def test_delta_pagination_token_and_idempotency() -> None:
    import re

    page1 = {"value": [ITEM], "@odata.nextLink": f"{BASE}/root/delta?page=2"}
    page2 = {
        "value": [{**ITEM, "id": "i2", "name": "b.md"}],
        "@odata.deltaLink": f"{BASE}/root/delta?token=NEW",
    }
    # One regex route for every delta URL: query matching cannot accidentally
    # re-serve page 1 (which would loop forever on the nextLink).
    respx.route(method="GET", url__regex=rf"{re.escape(BASE)}/root/delta.*").mock(
        side_effect=[
            httpx.Response(200, json=page1),
            httpx.Response(200, json=page2),
            httpx.Response(200, json=page2),
        ]
    )
    state = InMemorySyncState()
    async with _client() as client:
        page = await _source(client).delta(state)
    assert {i.item_id for i in page.items} == {"i1", "i2"}
    assert page.delta_token == f"{BASE}/root/delta?token=NEW"
    assert await state.get_token("tenant-a", "d1") == page.delta_token
    # idempotent: the same items are not redelivered
    async with _client() as client:
        again = await _source(client).delta(state)
    assert again.items == []


@pytest.mark.asyncio
@respx.mock
async def test_delta_429_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    import palimpsesto.connectors.graph as graph_module

    delays: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(graph_module.asyncio, "sleep", _fake_sleep)
    respx.get(f"{BASE}/root/delta").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "4"}),
            httpx.Response(
                200, json={"value": [], "@odata.deltaLink": f"{BASE}/root/delta?token=T"}
            ),
        ]
    )
    async with _client() as client:
        await _source(client).delta(InMemorySyncState())
    assert delays and delays[0] == 4.0


@pytest.mark.asyncio
@respx.mock
async def test_delta_rejects_ssrf_nextlink() -> None:
    respx.get(f"{BASE}/root/delta").mock(
        return_value=httpx.Response(
            200, json={"value": [], "@odata.nextLink": "https://evil.example/x"}
        )
    )
    async with _client() as client:
        with pytest.raises(GraphError):
            await _source(client).delta(InMemorySyncState())


@pytest.mark.asyncio
@respx.mock
async def test_malformed_graph_payload() -> None:
    respx.get(f"{BASE}/root/delta").mock(
        return_value=httpx.Response(200, json=["not", "an", "object"])
    )
    async with _client() as client:
        with pytest.raises(GraphError):
            await _source(client).delta(InMemorySyncState())


@pytest.mark.asyncio
@respx.mock
async def test_versions_parsed() -> None:
    respx.get(f"{BASE}/items/i1/versions").mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": "2.0",
                        "lastModifiedDateTime": "2024-02-01T00:00:00Z",
                        "@odata.etag": "e2",
                    },
                    {"id": "1.0", "lastModifiedDateTime": "2024-01-01T00:00:00Z"},
                    {"no_id": True},
                ]
            },
        )
    )
    async with _client() as client:
        versions = await _source(client).versions("i1")
    assert [v.version_id for v in versions] == ["2.0", "1.0"]


def test_to_ingest_and_map_versions() -> None:
    item = DriveItem(
        "i1", "doc.md", "politicas/doc.md", "e1", None, datetime(2024, 1, 2, tzinfo=UTC)
    )
    version = SharePointVersion("1.0", datetime(2024, 1, 2, tzinfo=UTC), "e1")
    sync = datetime(2024, 3, 1, tzinfo=UTC)
    mapped = SharePointDeltaSource.to_ingest(item, version, content_sha256="h" * 64, sync_time=sync)
    assert mapped["valid_from"].isoformat() == "2024-01-02"
    assert mapped["known_from"] == sync
    assert mapped["content_hash"] == "h" * 64
    ordered = SharePointDeltaSource.map_versions(
        [SharePointVersion("2.0", datetime(2024, 2, 1, tzinfo=UTC), None), version], sync_time=sync
    )
    assert [v["revision_id"] for v in ordered] == ["1.0", "2.0"]
    deleted = DriveItem("i2", "x", "x", None, None, datetime(2024, 1, 1, tzinfo=UTC), deleted=True)
    with pytest.raises(GraphError):
        SharePointDeltaSource.to_ingest(deleted, version, content_sha256="h" * 64, sync_time=sync)


@pytest.mark.asyncio
async def test_inmemory_state_is_tenant_isolated() -> None:
    state = InMemorySyncState()
    await state.set_token("tenant-a", "d1", "A")
    await state.set_token("tenant-b", "d1", "B")
    await state.set_item_key("tenant-a", "d1", "i1", "k")
    assert await state.get_token("tenant-a", "d1") == "A"
    assert await state.get_token("tenant-b", "d1") == "B"
    assert await state.get_item_key("tenant-b", "d1", "i1") is None


@pytest.mark.integration
@pytest.mark.asyncio
async def test_db_sync_state_roundtrip_and_tenant_scope() -> None:
    """DbSyncState persists the token/item keys and is tenant-scoped."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from palimpsesto.connectors.sharepoint import DbSyncState
    from palimpsesto.db.session import db

    try:
        async with db.engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        skip_or_fail_db("no real database available")
    engine = create_async_engine(
        "postgresql+asyncpg://migrator:migrator_dev@localhost:5432/palimpsesto"
    )
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE sharepoint_sync_state RESTART IDENTITY CASCADE"))
    finally:
        await engine.dispose()

    async with db.session(tenant_id="tenant-a") as session:
        state = DbSyncState(session)
        await state.set_token("tenant-a", "d1", "tok-A")
        await state.set_item_key("tenant-a", "d1", "i1", "etag-1")
        await session.commit()
    async with db.session(tenant_id="tenant-a") as session:
        state = DbSyncState(session)
        assert await state.get_token("tenant-a", "d1") == "tok-A"
        assert await state.get_item_key("tenant-a", "d1", "i1") == "etag-1"
    async with db.session(tenant_id="tenant-b") as session:
        state = DbSyncState(session)
        # RLS hides tenant-a rows from tenant-b
        assert await state.get_token("tenant-a", "d1") is None


@pytest.mark.asyncio
async def test_deleted_item_is_pruned_from_state() -> None:
    """Deleted items are forgotten so sync state stays bounded."""
    state = InMemorySyncState()
    await state.set_item_key("t", "d", "i1", "k")
    await state.remove_item_key("t", "d", "i1")
    assert await state.get_item_key("t", "d", "i1") is None


@pytest.mark.asyncio
@respx.mock
async def test_delta_without_commit_is_resumable() -> None:
    """commit=False persists nothing; commit() persists token and keys."""
    page = {"value": [ITEM], "@odata.deltaLink": f"{BASE}/root/delta?token=T"}
    respx.get(f"{BASE}/root/delta").mock(return_value=httpx.Response(200, json=page))
    state = InMemorySyncState()
    async with _client() as client:
        source = _source(client)
        batch = await source.delta(state, commit=False)
    assert batch.items
    assert await state.get_token("tenant-a", "d1") is None
    assert await state.get_item_key("tenant-a", "d1", "i1") is None
    await source.commit(state, batch)
    assert await state.get_token("tenant-a", "d1") == batch.delta_token
    assert await state.get_item_key("tenant-a", "d1", "i1") == "etag-1"


@pytest.mark.asyncio
@respx.mock
async def test_get_bytes_and_size_limit() -> None:
    respx.get(f"{BASE}/content").mock(return_value=httpx.Response(200, content=b"abc"))
    async with _client() as client:
        assert await client.get_bytes(f"{BASE}/content") == b"abc"
        with pytest.raises(GraphError):
            await client.get_bytes(f"{BASE}/content", max_bytes=2)


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_graph_contract() -> None:
    """Live Graph smoke test; skipped without a token/site/drive (human gate H9)."""
    import os

    token = os.environ.get("PALIMPSESTO_GRAPH_TOKEN")
    site = os.environ.get("PALIMPSESTO_GRAPH_SITE_ID")
    drive = os.environ.get("PALIMPSESTO_GRAPH_DRIVE_ID")
    if not (token and site and drive):
        pytest.skip("live Graph credentials not set")
    async with GraphClient(token) as client:
        source = SharePointDeltaSource(client, site_id=site, drive_id=drive, tenant_id="live")
        page = await source.delta(InMemorySyncState(), commit=False)
        assert isinstance(page.items, list)

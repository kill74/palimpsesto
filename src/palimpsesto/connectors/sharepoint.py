"""SharePoint document source via Microsoft Graph delta sync.

ASSUMPTION (to be confirmed by the maintainer): SharePoint is a second-
generation connector using Graph **delta sync** and drive-item **version
history**. Deletions, renames and moves are derived from the delta payload;
sync is resumable (delta token) and idempotent (eTag/content hash).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol

from palimpsesto.connectors.graph import GraphClient, GraphError


@dataclass(frozen=True)
class DriveItem:
    """A normalized file drive item from a delta page."""

    item_id: str
    name: str
    path: str
    e_tag: str | None
    content_hash: str | None
    last_modified: datetime
    deleted: bool = False
    is_folder: bool = False

    @property
    def idempotency_key(self) -> str:
        """Stable key: eTag if present, else content hash, else modification time."""
        return self.e_tag or self.content_hash or self.last_modified.isoformat()


@dataclass(frozen=True)
class SharePointVersion:
    """One version of a drive item."""

    version_id: str
    last_modified: datetime
    e_tag: str | None


@dataclass
class DeltaPage:
    """One sync batch: normalized items plus the next delta token."""

    items: list[DriveItem] = field(default_factory=list)
    delta_token: str | None = None


class SyncState(Protocol):
    """Resumable, tenant-scoped sync state."""

    async def get_token(self, tenant: str, drive: str) -> str | None:
        """Return the stored delta token (or None)."""
        ...

    async def set_token(self, tenant: str, drive: str, token: str) -> None:
        """Store the delta token."""
        ...

    async def get_item_key(self, tenant: str, drive: str, item_id: str) -> str | None:
        """Return the last-seen idempotency key for an item."""
        ...

    async def set_item_key(self, tenant: str, drive: str, item_id: str, key: str) -> None:
        """Store the idempotency key for an item."""
        ...

    async def remove_item_key(self, tenant: str, drive: str, item_id: str) -> None:
        """Forget an item (deleted upstream) to keep the state bounded."""
        ...


class InMemorySyncState:
    """Process-local sync state (tests and single-run syncs)."""

    def __init__(self) -> None:
        """Create empty state maps."""
        self._tokens: dict[tuple[str, str], str] = {}
        self._items: dict[tuple[str, str, str], str] = {}

    async def get_token(self, tenant: str, drive: str) -> str | None:
        """Return the stored delta token (or None)."""
        return self._tokens.get((tenant, drive))

    async def set_token(self, tenant: str, drive: str, token: str) -> None:
        """Store the delta token."""
        self._tokens[(tenant, drive)] = token

    async def get_item_key(self, tenant: str, drive: str, item_id: str) -> str | None:
        """Return the last-seen idempotency key for an item."""
        return self._items.get((tenant, drive, item_id))

    async def set_item_key(self, tenant: str, drive: str, item_id: str, key: str) -> None:
        """Store the idempotency key for an item."""
        self._items[(tenant, drive, item_id)] = key

    async def remove_item_key(self, tenant: str, drive: str, item_id: str) -> None:
        """Forget a deleted item (bounded state)."""
        self._items.pop((tenant, drive, item_id), None)


def _parse_dt(value: Any) -> datetime:
    """Parse a Graph ISO timestamp into an aware UTC datetime."""
    if not isinstance(value, str):
        return datetime.now(UTC)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return datetime.now(UTC)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def normalize_item(raw: dict[str, Any]) -> DriveItem | None:
    """Convert a Graph driveItem into `DriveItem` (None if unusable).

    A `deleted` facet marks removal; folders are kept (flagged) so callers can
    skip them. A malformed item (no id) returns None (skipped, never crashes).
    """
    item_id = raw.get("id")
    if not isinstance(item_id, str) or not item_id:
        return None
    parent = (raw.get("parentReference") or {}).get("path") or ""
    name = str(raw.get("name") or "")
    deleted = "deleted" in raw
    folder = "folder" in raw
    file_facet = raw.get("file") or {}
    hashes = file_facet.get("hashes") or {}
    return DriveItem(
        item_id=item_id,
        name=name,
        path=f"{parent}/{name}".strip("/"),
        e_tag=raw.get("eTag") or raw.get("@odata.etag"),
        content_hash=hashes.get("sha256Hash") or hashes.get("quickXorHash"),
        last_modified=_parse_dt(raw.get("lastModifiedDateTime")),
        deleted=deleted,
        is_folder=folder,
    )


class SharePointDeltaSource:
    """Delta sync + version history for one SharePoint drive."""

    def __init__(
        self, client: GraphClient, *, site_id: str, drive_id: str, tenant_id: str
    ) -> None:
        """Bind the Graph client and the site/drive/tenant."""
        self.client = client
        self.site_id = site_id
        self.drive_id = drive_id
        self.tenant_id = tenant_id

    @property
    def base_url(self) -> str:
        """Drive URL."""
        return (
            f"https://graph.microsoft.com/v1.0/sites/{self.site_id}"
            f"/drives/{self.drive_id}"
        )

    async def delta(self, state: SyncState, *, commit: bool = True) -> DeltaPage:
        """Fetch one delta batch (resumable), optionally persisting progress.

        Duplicate deliveries (same idempotency key) are dropped, which makes
        re-running a sync safe. With `commit=False` nothing is persisted: the
        caller processes the items and calls `commit` only after success, so a
        partial failure resumes from the previous token.

        Args:
            state: Sync-state store.
            commit: Persist the delta token and item keys before returning.

        Returns:
            One delta page.
        """
        token = await state.get_token(self.tenant_id, self.drive_id)
        url = token or f"{self.base_url}/root/delta"
        page = DeltaPage()
        async for chunk in self.client.iter_pages(url):
            for raw in chunk.get("value", []):
                item = normalize_item(raw)
                if item is None:
                    continue
                if item.idempotency_key == await state.get_item_key(
                    self.tenant_id, self.drive_id, item.item_id
                ):
                    continue  # idempotent: already processed
                page.items.append(item)
            page.delta_token = chunk.get("@odata.deltaLink") or page.delta_token
        if commit:
            await self.commit(state, page)
        return page

    async def commit(self, state: SyncState, page: DeltaPage) -> None:
        """Persist a processed delta page (token + idempotency keys).

        Args:
            state: Sync-state store.
            page: Page whose items were successfully processed.
        """
        if page.delta_token:
            await state.set_token(self.tenant_id, self.drive_id, page.delta_token)
        for item in page.items:
            if item.deleted:
                await state.remove_item_key(self.tenant_id, self.drive_id, item.item_id)
            else:
                await state.set_item_key(
                    self.tenant_id, self.drive_id, item.item_id, item.idempotency_key
                )

    async def versions(self, item_id: str) -> list[SharePointVersion]:
        """Fetch version history for an item (newest first as Graph returns)."""
        data = await self.client.get_json(f"{self.base_url}/items/{item_id}/versions")
        out: list[SharePointVersion] = []
        for raw in data.get("value", []):
            vid = raw.get("id")
            if not isinstance(vid, str):
                continue
            out.append(
                SharePointVersion(
                    version_id=vid,
                    last_modified=_parse_dt(raw.get("lastModifiedDateTime")),
                    e_tag=raw.get("@odata.etag") or raw.get("eTag"),
                )
            )
        return out

    @staticmethod
    def to_ingest(
        item: DriveItem, version: SharePointVersion, *, content_sha256: str, sync_time: datetime
    ) -> dict[str, Any]:
        """Map a SharePoint version to Palimpsesto ingestion fields.

        Valid time = the file's modification date; knowledge time = sync time
        (the system learned it now, see ADR 0002).
        """
        if item.deleted:
            raise GraphError("cannot ingest a deleted item")
        return {
            "title": item.path or item.name,
            "source_uri": f"sharepoint://{item.item_id}",
            "valid_from": version.last_modified.date(),
            "known_from": sync_time.astimezone(UTC),
            "content_hash": content_sha256,
            "revision_id": version.version_id,
            "path": item.path,
        }

    @staticmethod
    def map_versions(
        versions: list[SharePointVersion], *, sync_time: datetime
    ) -> list[dict[str, Any]]:
        """Order versions chronologically and map each to valid/known times."""
        ordered = sorted(versions, key=lambda v: v.last_modified)
        return [
            {
                "revision_id": v.version_id,
                "valid_from": v.last_modified.date().isoformat(),
                "known_from": sync_time.astimezone(UTC).isoformat(),
            }
            for v in ordered
        ]

    @staticmethod
    def valid_date(item: DriveItem) -> date:
        """Valid-time date for an item (modification date)."""
        return item.last_modified.date()


class DbSyncState:
    """Tenant-scoped sync state persisted in `sharepoint_sync_state` (RLS)."""

    def __init__(self, session: Any) -> None:
        """Bind an async session (the tenant is enforced by RLS + ORM filter)."""
        self.session = session

    async def _row(self, tenant: str, drive: str) -> Any:
        """Return the sync-state row for (tenant, drive), or None.

        Args:
            tenant: Tenant id.
            drive: Drive id.

        Returns:
            The ORM row or None.
        """
        from sqlalchemy import select

        from palimpsesto.db.models import SharePointSyncState

        return (
            await self.session.execute(
                select(SharePointSyncState).where(
                    SharePointSyncState.tenant_id == tenant,
                    SharePointSyncState.drive_id == drive,
                )
            )
        ).scalar_one_or_none()

    async def _ensure(self, tenant: str, drive: str) -> Any:
        """Get or create the sync-state row for (tenant, drive).

        Args:
            tenant: Tenant id.
            drive: Drive id.

        Returns:
            The existing or newly created ORM row.
        """
        from palimpsesto.db.models import SharePointSyncState

        row = await self._row(tenant, drive)
        if row is None:
            row = SharePointSyncState(tenant_id=tenant, drive_id=drive, item_keys={})
            self.session.add(row)
            await self.session.flush()
        return row

    async def get_token(self, tenant: str, drive: str) -> str | None:
        """Return the stored delta token (or None)."""
        row = await self._row(tenant, drive)
        return None if row is None else row.delta_token

    async def set_token(self, tenant: str, drive: str, token: str) -> None:
        """Store the delta token."""
        row = await self._ensure(tenant, drive)
        row.delta_token = token

    async def get_item_key(self, tenant: str, drive: str, item_id: str) -> str | None:
        """Return the last-seen idempotency key for an item."""
        row = await self._row(tenant, drive)
        if row is None or not isinstance(row.item_keys, dict):
            return None
        value = row.item_keys.get(item_id)
        return None if value is None else str(value)

    async def set_item_key(self, tenant: str, drive: str, item_id: str, key: str) -> None:
        """Store the idempotency key for an item (tracks JSON mutation)."""
        from sqlalchemy.orm.attributes import flag_modified

        row = await self._ensure(tenant, drive)
        keys = dict(row.item_keys or {})
        keys[item_id] = key
        row.item_keys = keys
        flag_modified(row, "item_keys")

    async def remove_item_key(self, tenant: str, drive: str, item_id: str) -> None:
        """Forget a deleted item (bounded state)."""
        from sqlalchemy.orm.attributes import flag_modified

        row = await self._row(tenant, drive)
        if row is None or not isinstance(row.item_keys, dict) or item_id not in row.item_keys:
            return
        keys = dict(row.item_keys)
        keys.pop(item_id, None)
        row.item_keys = keys
        flag_modified(row, "item_keys")

"""SharePoint source via Microsoft Graph delta sync and version history.

This module is the connector boundary: it normalises raw Graph driveItem
payloads into ``DriveItem``/``SharePointVersion`` values and persists
resumable sync state, but it never ingests anything itself (that is
``palimpsesto.ingest.sharepoint_sync`` driving the normal pipeline).
Deletions, renames and moves are derived from the delta payload: renamed
or moved items arrive with a new path under the same item ID, deleted
items carry a ``deleted`` facet, and both are represented in the same
normalized stream.

Contract highlights:

* Resumable: a delta token (the full ``@odata.deltaLink`` URL) is stored
  per ``(tenant_id, drive_id)`` and reused as the next fetch URL. State is
  only advanced by ``commit`` -- callers that process items themselves
  must fetch with ``commit=False`` and commit after success, so a partial
  failure resumes from the previous token instead of skipping items.
* Idempotent: each item carries an ``idempotency_key`` (eTag, else content
  hash, else modification time) and duplicates already recorded in the
  sync state are dropped during ``delta``. Re-running a processed sync is
  therefore safe -- with the caveat that dedup is evaluated against the
  state as of fetch time, not against items earlier in the same fetch.
* Path safety: site/drive/item identifiers are URL-quoted with
  ``safe=''`` when building request URLs, so a separator inside an ID
  cannot escape its path segment.
* Tenancy: every state lookup is scoped by ``(tenant_id, drive_id)``;
  ``DbSyncState`` additionally relies on the caller's session/transaction
  (it flushes a newly created row but never commits).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol

from palimpsesto.connectors.graph import GraphClient, GraphError


@dataclass(frozen=True)
class DriveItem:
    """A normalised file drive item from a delta page (folders included, flagged).

    ``path`` is the parent reference path joined with ``name`` (leading and
    trailing slashes stripped), so it doubles as the ingestion title.
    ``content_hash`` prefers Graph's ``sha256Hash`` and falls back to
    ``quickXorHash``; it is a provider checksum, not the locally computed
    SHA-256 the pipeline deduplicates by. A ``deleted`` item is a tombstone
    for ``item_id``; callers decide what deletion means locally.
    """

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
        """Return the stable dedup key: eTag, else content hash, else modification time.

        Returns:
            The first non-empty of ``e_tag`` / ``content_hash``, or the ISO
            modification timestamp as a last resort. Missing/unparseable
            timestamps normalize to the fixed :data:`UNPARSEABLE_TIMESTAMP`
            sentinel, so the fallback key is stable across re-deliveries
            instead of a fresh fabricated "now" that never dedups.
        """
        return self.e_tag or self.content_hash or self.last_modified.isoformat()


@dataclass(frozen=True)
class SharePointVersion:
    """One historical version of a drive item, as returned by Graph.

    Only identity and timing are captured here; downloading a version's
    bytes is a separate, caller-driven step (see ``GraphClient.get_bytes``).
    """

    version_id: str
    last_modified: datetime
    e_tag: str | None


@dataclass
class DeltaPage:
    """One sync batch: normalised items plus the next delta token.

    ``SharePointDeltaSource.delta`` aggregates *every* ``@odata`` page of a
    fetch into a single ``DeltaPage``; ``delta_token`` is the last
    ``@odata.deltaLink`` seen (``None`` when the response carried none, in
    which case committing stores no token and the next sync restarts from
    the root delta URL).
    """

    items: list[DriveItem] = field(default_factory=list)
    delta_token: str | None = None


class SyncState(Protocol):
    """Resumable, tenant-scoped sync-state store required by the delta source.

    Implementations key everything by ``(tenant, drive)``: a token belongs
    to one drive of one tenant, and item keys additionally to one item.
    Persistence and transaction boundaries are the implementation's
    contract -- ``DbSyncState`` flushes but leaves commit to the caller's
    session, while ``InMemorySyncState`` applies writes immediately and
    loses them on process exit. ``remove_item_key`` exists so state for
    upstream-deleted items does not grow without bound.
    """

    async def get_token(self, tenant: str, drive: str) -> str | None:
        """Return the stored delta token for ``(tenant, drive)``, or ``None``.

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.

        Returns:
            The stored delta-link URL string, or ``None`` when this
            ``(tenant, drive)`` has never completed a committed sync.
        """
        ...

    async def set_token(self, tenant: str, drive: str, token: str) -> None:
        """Store the delta token for ``(tenant, drive)``, replacing any prior one.

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.
            token: The ``@odata.deltaLink`` URL to resume from next time.
        """
        ...

    async def get_item_key(self, tenant: str, drive: str, item_id: str) -> str | None:
        """Return the last-seen idempotency key for one item, or ``None``.

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.
            item_id: Graph drive-item ID.

        Returns:
            The recorded key used for duplicate-delivery suppression, or
            ``None`` when the item was never committed (or was removed).
        """
        ...

    async def set_item_key(self, tenant: str, drive: str, item_id: str, key: str) -> None:
        """Record ``key`` as the processed idempotency key for one item.

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.
            item_id: Graph drive-item ID.
            key: The item's ``DriveItem.idempotency_key`` at processing time.
        """
        ...

    async def remove_item_key(self, tenant: str, drive: str, item_id: str) -> None:
        """Forget one item's recorded key (deleted upstream; keeps state bounded).

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.
            item_id: Graph drive-item ID to forget. Missing entries are
                a no-op, not an error.
        """
        ...


class InMemorySyncState:
    """Process-local sync state for tests and single-run syncs.

    Writes apply immediately and are lost on process exit -- there is no
    durability and no locking, so concurrent tasks share plain dicts
    without synchronisation. Use ``DbSyncState`` whenever a sync must
    survive a restart or a long-running service must resume where it stopped.
    """

    def __init__(self) -> None:
        """Create empty token and item-key maps."""
        self._tokens: dict[tuple[str, str], str] = {}
        self._items: dict[tuple[str, str, str], str] = {}

    async def get_token(self, tenant: str, drive: str) -> str | None:
        """Return the in-memory delta token for ``(tenant, drive)``, or ``None``.

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.

        Returns:
            The stored token, or ``None`` if none was set in this process.
        """
        return self._tokens.get((tenant, drive))

    async def set_token(self, tenant: str, drive: str, token: str) -> None:
        """Store the delta token for ``(tenant, drive)`` in memory, replacing any prior one.

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.
            token: The ``@odata.deltaLink`` URL to resume from.
        """
        self._tokens[(tenant, drive)] = token

    async def get_item_key(self, tenant: str, drive: str, item_id: str) -> str | None:
        """Return the in-memory idempotency key for one item, or ``None``.

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.
            item_id: Graph drive-item ID.

        Returns:
            The recorded key, or ``None`` when absent in this process.
        """
        return self._items.get((tenant, drive, item_id))

    async def set_item_key(self, tenant: str, drive: str, item_id: str, key: str) -> None:
        """Record an item's idempotency key in memory.

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.
            item_id: Graph drive-item ID.
            key: The item's ``DriveItem.idempotency_key``.
        """
        self._items[(tenant, drive, item_id)] = key

    async def remove_item_key(self, tenant: str, drive: str, item_id: str) -> None:
        """Forget one item's key in memory (no-op when absent).

        Args:
            tenant: Tenant identifier scoping the entry.
            drive: Drive identifier scoping the entry.
            item_id: Graph drive-item ID to forget.
        """
        self._items.pop((tenant, drive, item_id), None)


#: Fixed sentinel for missing/unparseable Graph timestamps. Deliberately
#: NOT ``now``: a fabricated current time becomes ``valid_from`` in sync
#: (superseding the true current version) and makes the idempotency
#: fallback key differ on every delivery so the item never dedups. The
#: sentinel sorts first, dedups stably, and lets sync quarantine the
#: affected versions instead of ingesting them at a fabricated date.
UNPARSEABLE_TIMESTAMP = datetime.min.replace(tzinfo=UTC)


def _parse_dt(value: Any) -> datetime:
    """Parse a Graph ISO timestamp into an aware datetime (naive assumed UTC).

    Args:
        value: Raw ``lastModifiedDateTime`` value from Graph.

    Returns:
        The parsed aware datetime; a naive value is assumed to be UTC.
        Non-string or unparseable input falls back to
        :data:`UNPARSEABLE_TIMESTAMP` rather than raising -- normalisation
        must not crash a sync over one bad timestamp, but the fallback
        must not masquerade as a real modification time either.
    """
    if not isinstance(value, str):
        return UNPARSEABLE_TIMESTAMP
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return UNPARSEABLE_TIMESTAMP
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def normalize_item(raw: dict[str, Any]) -> DriveItem | None:
    """Convert a raw Graph driveItem payload into a ``DriveItem``.

    A ``deleted`` facet marks removal; folders are kept (flagged via
    ``is_folder``) so the *caller* decides to skip them -- this function
    does not filter. Path is ``parentReference.path`` joined with ``name``
    and stripped of edge slashes; ``e_tag`` comes from ``eTag`` or
    ``@odata.etag``; ``content_hash`` prefers ``sha256Hash`` over
    ``quickXorHash``.

    Args:
        raw: One entry of a delta response's ``value`` list. Nested
            facets (``parentReference``, ``file.hashes``) are assumed to be
            dicts when present.

    Returns:
        The normalised item, or ``None`` when the payload carries no usable
        string ``id`` -- such entries are skipped by the caller instead of
        aborting the whole sync.
    """
    item_id = raw.get("id")
    if not isinstance(item_id, str) or not item_id:
        return None

    def _as_dict(value: Any) -> dict[str, Any]:
        """Return ``value`` when it is a dict, else an empty dict."""
        return value if isinstance(value, dict) else {}

    parent = str(_as_dict(raw.get("parentReference")).get("path") or "")
    name = str(raw.get("name") or "")
    deleted = "deleted" in raw
    folder = "folder" in raw
    file_facet = _as_dict(raw.get("file"))
    hashes = _as_dict(file_facet.get("hashes"))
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
    """Delta sync and version history for one drive of one tenant.

    Holds no sync state itself: progress lives in the ``SyncState`` store
    handed to each call, keyed by ``(tenant_id, drive_id)``. The instance
    is safe to reuse across syncs; concurrent syncs on one drive would
    both read the same token and race to commit, so callers should run at
    most one sync per drive at a time.
    """

    def __init__(self, client: GraphClient, *, site_id: str, drive_id: str, tenant_id: str) -> None:
        """Bind the Graph client and the site/drive/tenant this source serves.

        Args:
            client: Graph client used for all requests (token/retries/SSRF
                policy live there, not here).
            site_id: Graph site identifier forming the base URL path.
            drive_id: Drive identifier; also the sync-state scope key.
            tenant_id: Tenant identifier; the sync-state scope key. Every
                state entry this source writes is under this pair, so two
                tenants sharing a drive ID never share progress.
        """
        self.client = client
        self.site_id = site_id
        self.drive_id = drive_id
        self.tenant_id = tenant_id

    @property
    def base_url(self) -> str:
        """Return the drive's Graph base URL, with site/drive IDs fully quoted.

        Returns:
            ``https://graph.microsoft.com/v1.0/sites/<site>/drives/<drive>``
            with both identifiers percent-encoded (``safe=''``), so a ``/``
            or other separator inside an ID cannot escape its path segment
            and reach a different Graph resource.
        """
        from urllib.parse import quote

        return (
            f"https://graph.microsoft.com/v1.0/sites/{quote(self.site_id, safe='')}"
            f"/drives/{quote(self.drive_id, safe='')}"
        )

    async def delta(self, state: SyncState, *, commit: bool = True) -> DeltaPage:
        """Fetch one aggregated delta batch, optionally persisting progress.

        All ``@odata`` pages of the fetch are aggregated into a single
        ``DeltaPage`` whose token is the last ``@odata.deltaLink`` seen.
        Entries normalising to ``None`` are skipped, and items whose
        idempotency key already matches the stored key are dropped, which
        makes re-running a processed sync safe. Dedup is checked against
        the state as of fetch time: the same item delivered twice inside
        one fetch (before any commit) is *not* deduplicated against itself.

        Args:
            state: Sync-state store scoped by this source's tenant/drive.
            commit: When ``True`` (default), persist the token and item
                keys via :meth:`commit` *before returning* -- i.e. before
                the caller has processed anything. Callers that ingest
                items themselves must pass ``commit=False`` and call
                :meth:`commit` only after every item succeeded, so a
                partial failure resumes from the previous token.

        Returns:
            One ``DeltaPage`` (aggregate of every fetched response page).

        Notes:
            ``GraphError`` from the underlying client propagates and
            nothing is committed in that case.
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
        """Persist a fully processed delta page: token first, then item keys.

        Deletes remove the item's key (bounded state); every other item's
        key is recorded for duplicate suppression. This is the commit half
        of the ``commit=False`` deferral pattern -- call it only after all
        items on the page were processed successfully.

        Args:
            state: Sync-state store scoped by this source's tenant/drive.
            page: Page whose items were successfully processed. A page
                without a ``delta_token`` stores no token (the previous
                token, if any, is left untouched) but still records keys.

        Notes:
            Atomicity is the store's business, not this method's: with
            ``DbSyncState`` all writes join the caller's transaction, so a
            caller rollback undoes token and keys together; with
            ``InMemorySyncState`` each write applies immediately, in the
            order token-then-keys.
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
        """Fetch one item's version history, preserving Graph's returned order.

        Args:
            item_id: Graph drive-item ID; percent-encoded (``safe=''``)
                into the request path so separators cannot escape the
                segment.

        Returns:
            Versions in the order Graph returned them (Graph typically
            returns newest first; no re-sorting is done here -- use
            :meth:`map_versions` for chronological order). Entries without
            a string version ``id`` are skipped. Only the first response
            page is read; a possible ``@odata.nextLink`` is not followed.

        Notes:
            ``GraphError`` from the underlying client propagates.
        """
        from urllib.parse import quote

        data = await self.client.get_json(
            f"{self.base_url}/items/{quote(item_id, safe='')}/versions"
        )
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
        """Map one SharePoint version to Palimpsesto ingestion fields (pure, no IO).

        Valid time is the version's modification date; knowledge time is
        the sync time -- when this system learned of the version, which is
        a different axis from when the file changed (see ADR 0002).

        Args:
            item: The drive item being ingested. Must not be deleted.
            version: The specific version whose bytes will be ingested.
            content_sha256: SHA-256 of the version's downloaded bytes,
                supplied by the caller; recorded here as ``content_hash``
                without being verified against anything.
            sync_time: Moment of synchronisation, converted to UTC.

        Returns:
            Dict with ``title`` (path or name), ``source_uri``
            (``sharepoint://<item_id>``), ``valid_from`` (a ``date``),
            ``known_from`` (aware UTC datetime), ``content_hash``,
            ``revision_id`` and ``path``. Note :meth:`map_versions`
            returns a different, ISO-string shape for bulk mapping.

        Raises:
            GraphError: If ``item`` is deleted -- tombstones have no
                version content to ingest.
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
        """Order versions chronologically and map each to valid/known times.

        Args:
            versions: Versions in any order (typically Graph's
                newest-first); sorted ascending by ``last_modified``
                without mutating the input list.
            sync_time: Knowledge time applied to every version, converted
                to UTC.

        Returns:
            One dict per version with ``revision_id``, ``valid_from``
            (ISO date string) and ``known_from`` (ISO UTC datetime
            string) -- note the string shapes differ from
            :meth:`to_ingest`'s ``date``/``datetime`` values. This helper
            inspects versions only -- deleted-item handling is the caller's
            job (unlike :meth:`to_ingest`, it raises nothing).
        """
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
        """Return an item's valid-time date: its modification date (no timezone math).

        Args:
            item: The drive item (deleted or not; the date is derived
                regardless, so callers must exclude tombstones themselves).

        Returns:
            ``item.last_modified.date()`` as recorded, without timezone
            conversion -- aware datetimes keep their own calendar date.
        """
        return item.last_modified.date()


class DbSyncState:
    """Sync state persisted in ``sharepoint_sync_state``, scoped by tenant and drive.

    Every query filters on ``(tenant_id, drive_id)`` in the ORM (row-level
    security in the database is a second, independent line of defence, not
    something this class enforces). Transaction ownership stays with the
    caller: creation of a new row is flushed so its keys are usable within
    the session, but nothing here commits -- a caller rollback undoes token
    and item-key writes together, which is exactly the atomicity the
    deferred-commit sync pattern relies on.
    """

    def __init__(self, session: Any) -> None:
        """Bind the async session used for all sync-state queries.

        Args:
            session: SQLAlchemy async session. Its transaction is the
                unit of durability: this class flushes a newly created
                state row but never commits.
        """
        self.session = session
        # Per-instance row cache: a sync run touches the same (tenant,
        # drive) row once per item, and re-SELECTing it (incl. the whole
        # item_keys JSON) per item made syncs O(items) queries + O(N^2)
        # JSON parsing. The cache lives only for this instance's session/
        # transaction, which is the sync unit of durability anyway.
        self._rows: dict[tuple[str, str], Any] = {}

    async def _row(self, tenant: str, drive: str) -> Any:
        """Return the sync-state row for ``(tenant, drive)``, or ``None``.

        Args:
            tenant: Tenant ID ORM filter value.
            drive: Drive ID ORM filter value.

        Returns:
            The ``SharePointSyncState`` row, or ``None`` when no sync has
            created one yet. ``scalar_one_or_none`` semantics apply: a
            (should-be-impossible) duplicate pair raises from SQLAlchemy
            rather than picking a row arbitrarily.
        """
        from sqlalchemy import select

        from palimpsesto.db.models import SharePointSyncState

        cache_key = (tenant, drive)
        if cache_key in self._rows:
            return self._rows[cache_key]
        row = (
            await self.session.execute(
                select(SharePointSyncState).where(
                    SharePointSyncState.tenant_id == tenant,
                    SharePointSyncState.drive_id == drive,
                )
            )
        ).scalar_one_or_none()
        self._rows[cache_key] = row
        return row

    async def _ensure(self, tenant: str, drive: str) -> Any:
        """Get or create the sync-state row for ``(tenant, drive)``, flushing creations.

        Args:
            tenant: Tenant ID filter/creation value.
            drive: Drive ID filter/creation value.

        Returns:
            The existing row, or a newly added row with empty
            ``item_keys``. New rows are flushed (visible to this session,
            still uncommitted) so subsequent writes in the same call flow
            operate on a persistent identity. Creation runs in a SAVEPOINT:
            a concurrent creator winning the unique (tenant, drive) race
            rolls back only this insert, and the winner's row is
            re-selected instead of surfacing an integrity error.

        Raises:
            IntegrityError: Only if the insert loses the race AND the
                re-select finds no winner row (winner itself rolled back).
        """
        from sqlalchemy import select
        from sqlalchemy.exc import IntegrityError

        from palimpsesto.db.models import SharePointSyncState

        row = await self._row(tenant, drive)
        if row is None:
            row = SharePointSyncState(tenant_id=tenant, drive_id=drive, item_keys={})
            self.session.add(row)
            try:
                async with self.session.begin_nested():
                    await self.session.flush()
            except IntegrityError:
                row = (
                    await self.session.execute(
                        select(SharePointSyncState).where(
                            SharePointSyncState.tenant_id == tenant,
                            SharePointSyncState.drive_id == drive,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    raise
            self._rows[(tenant, drive)] = row
        return row

    async def get_token(self, tenant: str, drive: str) -> str | None:
        """Return the persisted delta token for ``(tenant, drive)``, or ``None``.

        Args:
            tenant: Tenant ID scoping the row.
            drive: Drive ID scoping the row.

        Returns:
            ``row.delta_token``, or ``None`` when no row exists yet -- the
            signal that the next delta fetch starts from the root URL.
        """
        row = await self._row(tenant, drive)
        return None if row is None else row.delta_token

    async def set_token(self, tenant: str, drive: str, token: str) -> None:
        """Persist the delta token on the ``(tenant, drive)`` row (creating it if needed).

        Args:
            tenant: Tenant ID scoping the row.
            drive: Drive ID scoping the row.
            token: The ``@odata.deltaLink`` URL to resume from. The write
                joins the caller's transaction; it is durable only when
                the caller commits.
        """
        row = await self._ensure(tenant, drive)
        row.delta_token = token

    async def get_item_key(self, tenant: str, drive: str, item_id: str) -> str | None:
        """Return the persisted idempotency key for one item, or ``None``.

        Args:
            tenant: Tenant ID scoping the row.
            drive: Drive ID scoping the row.
            item_id: Graph drive-item ID to look up in the JSON key map.

        Returns:
            The stored key coerced to ``str``, or ``None`` when there is no
            row, the stored ``item_keys`` is not a dict, or the item is
            absent -- all treated identically as "not yet processed".
        """
        row = await self._row(tenant, drive)
        if row is None or not isinstance(row.item_keys, dict):
            return None
        value = row.item_keys.get(item_id)
        return None if value is None else str(value)

    async def set_item_key(self, tenant: str, drive: str, item_id: str, key: str) -> None:
        """Record one item's idempotency key in the row's JSON ``item_keys`` map.

        Args:
            tenant: Tenant ID scoping the row.
            drive: Drive ID scoping the row.
            item_id: Graph drive-item ID to record.
            key: The item's ``DriveItem.idempotency_key``. The loaded dict
                is mutated in place and marked with ``flag_modified`` so
                SQLAlchemy's JSON change tracking cannot miss the write
                (copying the whole map per item made a page O(N^2) bytes).
                Durable only on the caller's commit.
        """
        from sqlalchemy.orm.attributes import flag_modified

        row = await self._ensure(tenant, drive)
        keys = row.item_keys if isinstance(row.item_keys, dict) else {}
        keys[item_id] = key
        row.item_keys = keys
        flag_modified(row, "item_keys")

    async def remove_item_key(self, tenant: str, drive: str, item_id: str) -> None:
        """Forget one item's persisted key (upstream deletion; keeps state bounded).

        Args:
            tenant: Tenant ID scoping the row.
            drive: Drive ID scoping the row.
            item_id: Graph drive-item ID to forget. A missing row, a
                non-dict ``item_keys``, or an absent item are all silent
                no-ops -- deleting an already-forgotten item must not fail
                a sync. The in-place mutate + ``flag_modified`` pattern
                matches ``set_item_key``.
        """
        from sqlalchemy.orm.attributes import flag_modified

        row = await self._row(tenant, drive)
        if row is None or not isinstance(row.item_keys, dict) or item_id not in row.item_keys:
            return
        row.item_keys.pop(item_id, None)
        flag_modified(row, "item_keys")

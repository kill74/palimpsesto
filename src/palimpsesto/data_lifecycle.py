"""Tenant-scoped data lifecycle: export, erasure, retention and audit log.

Safety model (technical controls only — **not** a GDPR/compliance claim):

* Destructive operations (``erase_tenant``, ``erase_document``,
  ``apply_retention``) default to ``dry_run=True``: they only count /
  list candidates and change nothing. Applying requires an exact
  confirmation-token string (``ERASE <tenant>``, ``ERASE <tenant> <id>``,
  ``RETENTION <tenant> <days>``) so a bare API call cannot destroy data
  by accident. The token is checked only on the apply path.
* Every applied operation appends one row to the append-only
  ``audit_log`` (actor, action, scope, per-table counts, request id —
  never document content or secrets) in the *same* transaction.
* Transaction ownership: this module flushes but never commits.
  ``write_audit`` flushes so the audit id exists for the return value;
  durability is the caller's transaction boundary (normally
  ``Database.session()``, which commits on clean exit). On an unscoped
  session without an explicit commit, close rolls everything back.
* Table coverage is derived from ORM metadata: any table with a
  ``tenant_id`` column is exportable/erasable unless listed in
  ``EXPORT_EXEMPT``/``ERASE_EXEMPT`` with a written reason, so a new
  tenant table cannot silently escape lifecycle handling (a registry
  test enforces the exemption lists).

Export streams row-by-row (``session.stream``) as JSONL plus a manifest
with a SHA-256 over the exact bytes written, so memory stays bounded
by one row regardless of tenant size. Erasure hard-deletes via the
``documents`` cascade plus a sweep of residual tenant rows, and also
purges the erased versions' raw snapshot files from disk (collected
before the delete, unlinked after it, confined to the snapshots tree)
so erased content does not survive on disk.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, TextIO

from sqlalchemy import delete, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.db.models import AuditLog, Base

logger = logging.getLogger(__name__)

# Tables intentionally NOT erased (with a written reason). The registry
# test fails if a future tenant table is neither erased nor listed here.
ERASE_EXEMPT: dict[str, str] = {
    "audit_log": "append-only accountability record; erasing it would defeat the audit trail",
}
# Export covers every tenant-scoped table, including audit_log: a tenant
# is entitled to see the accountability record of what was done to it.
EXPORT_EXEMPT: dict[str, str] = {}


def _tenant_tables(exempt: dict[str, str]) -> list[str]:
    """List tenant-scoped tables from ORM metadata, minus exempt ones.

    Args:
        exempt: Table name -> reason mapping to exclude.

    Returns:
        Sorted names of tables carrying a ``tenant_id`` column that are
        not in ``exempt``. Sorting keeps export order deterministic.
    """
    return sorted(
        name
        for name, table in Base.metadata.tables.items()
        if "tenant_id" in table.columns and name not in exempt
    )


def erasable_tables() -> list[str]:
    """Return tenant tables erasure must cover (all but ``ERASE_EXEMPT``)."""
    return _tenant_tables(ERASE_EXEMPT)


def exportable_tables() -> list[str]:
    """Return tenant tables export must cover (all but ``EXPORT_EXEMPT``)."""
    return _tenant_tables(EXPORT_EXEMPT)


def _json_default(value: Any) -> Any:
    """Serialize DB values that JSON cannot represent natively.

    Dates/datetimes become ISO-8601 strings, ``Decimal`` its string form
    (avoiding float rounding), bytes-like values hex, and anything else
    falls back to ``str(value)`` so export never dies on an exotic type.

    Args:
        value: The non-native-JSON value to convert.

    Returns:
        A JSON-serializable stand-in for ``value``.
    """
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return str(value)


async def write_audit(
    session: AsyncSession,
    *,
    tenant: str,
    actor: str,
    action: str,
    scope: str | None,
    counts: dict[str, int],
    request_id: str | None = None,
) -> AuditLog:
    """Append one audit entry (counts/metadata only, never content/secrets).

    The entry is flushed (so ``entry.id`` is populated for return
    values) but deliberately **not committed**: the audit row must land
    in the caller's transaction, so an operation and its audit record
    commit or roll back together.

    Args:
        session: Session whose transaction will carry the audit row.
        tenant: Tenant the action applies to.
        actor: Human/automation identity performing the action.
        action: Verb recorded, e.g. ``"erase"``, ``"retention"``.
        scope: What was acted on, e.g. ``"tenant:<id>"``.
        counts: Per-table row counts for the action.
        request_id: Optional correlation id from the triggering request.

    Returns:
        The flushed ``AuditLog`` entry (id assigned, not yet committed).
    """
    entry = AuditLog(
        tenant_id=tenant,
        actor=actor,
        action=action,
        scope=scope,
        counts=counts,
        request_id=request_id,
    )
    session.add(entry)
    await session.flush()
    return entry


async def export_tenant(session: AsyncSession, tenant: str, out: TextIO) -> dict[str, Any]:
    """Stream one tenant's rows as JSONL to ``out``; return a manifest dict.

    One ``{"table": name, "row": {...}}`` JSON object per line, tables
    in sorted order, rows ordered by ``id``. Uses ``session.stream``
    (server-side cursor) so memory stays bounded by one row. The
    returned manifest is *not* written to ``out`` — the caller decides
    where it goes (response body/file). Its ``sha256`` covers exactly
    the JSONL bytes written (UTF-8, newline included), not the
    manifest itself, so receivers can verify the payload before
    trusting the manifest.

    Failure mode: if writing or serializing a row fails mid-stream,
    the ``finally`` block closes the server-side cursor, the exception
    propagates, no manifest is returned, and ``out`` keeps the partial
    prefix already written — callers must discard partial exports.

    Args:
        session: Session to stream from (tenant filter is applied
            explicitly in SQL, so this works on unscoped sessions too).
        tenant: Tenant whose rows are exported.
        out: Text stream receiving the JSONL payload.

    Returns:
        Manifest with ``tenant``, ``format``, ``generated_at``,
        per-table ``tables`` counts, total ``rows`` and ``sha256``.
    """
    hasher = hashlib.sha256()
    manifest: dict[str, Any] = {
        "tenant": tenant,
        "format": "jsonl",
        "generated_at": datetime.now(UTC).isoformat(),
        "tables": {},
    }
    total = 0
    for name in exportable_tables():
        table = Base.metadata.tables[name]
        count = 0
        result = await session.stream(
            select(table).where(table.c.tenant_id == tenant).order_by(table.c.id)
        )
        try:
            async for row in result:
                # Stdlib json deliberately: orjson was evaluated (~9x on
                # embedding-heavy rows) but rejected — PYSEC-2026-4403..4406
                # are unpatched heap overflows in orjson.dumps() triggered
                # by attacker-controlled list contents, exactly this
                # tenant-row shape. Revisit only on a fixed orjson release.
                line = (
                    json.dumps(
                        {"table": name, "row": dict(row._mapping)},
                        ensure_ascii=False,
                        default=_json_default,
                    )
                    + "\n"
                )
                out.write(line)
                hasher.update(line.encode("utf-8"))
                count += 1
        finally:
            # Close the server-side cursor even when a write/serialization
            # failure abandons iteration mid-stream.
            close = getattr(result, "close", None)
            if close is not None:
                await close()
        manifest["tables"][name] = count
        total += count
    manifest["rows"] = total
    manifest["sha256"] = hasher.hexdigest()
    return manifest


async def _count_tenant(session: AsyncSession, tenant: str, tables: list[str]) -> dict[str, int]:
    """Count one tenant's rows per table (the dry-run/audit snapshot).

    One UNION-ALL statement instead of one COUNT round-trip per table
    (the registry has ~6 tenant tables; erasure previews paid 6 RTTs
    for a single dict).

    Args:
        session: Session to count on.
        tenant: Tenant to count rows for.
        tables: Table names to count (from ``erasable_tables()``).

    Returns:
        Mapping of table name to that tenant's row count; every
        requested table is present (possibly 0), ``{}`` for no tables.
    """
    if not tables:
        return {}
    statements = [
        select(literal(name).label("table_name"), func.count().label("n"))
        .select_from(Base.metadata.tables[name])
        .where(Base.metadata.tables[name].c.tenant_id == tenant)
        for name in tables
    ]
    rows = (await session.execute(union_all(*statements))).all()
    return {str(r[0]): int(r[1]) for r in rows}


async def _collect_raw_paths(
    session: AsyncSession, tenant: str, document_ids: list[int]
) -> list[str]:
    """Snapshot file paths belonging to ``document_ids`` of one tenant.

    Collected BEFORE the rows are deleted (afterwards the paths are gone).
    Tenant-scoped via the documents join, so a caller can never purge
    another tenant's files through this helper.
    """
    if not document_ids:
        return []
    documents = Base.metadata.tables["documents"]
    versions = Base.metadata.tables["document_versions"]
    rows = (
        await session.execute(
            select(versions.c.raw_path)
            .join(documents, documents.c.id == versions.c.document_id)
            .where(
                documents.c.tenant_id == tenant,
                versions.c.document_id.in_(document_ids),
                versions.c.raw_path.is_not(None),
            )
        )
    ).all()
    return [str(r[0]) for r in rows if r[0]]


async def _delete_document_trees(
    session: AsyncSession, tenant: str, document_ids: list[int]
) -> None:
    """Delete many documents' contradictions/chunks/versions/doc in bulk.

    Batched counterpart of the former per-document loop (retention
    applying N candidates paid 4 statements per document): versions,
    chunks and contradictions are collected with IN-lists over the
    whole id set, then deleted in three bulk statements plus the
    documents delete. The FK cascade does this on PostgreSQL, but
    SQLite connections without ``PRAGMA foreign_keys`` silently
    orphaned the children — deleting children first (tenant-scoped at
    every step) makes erasure correct regardless of cascade
    enforcement; on PostgreSQL the cascade then simply finds nothing
    left to remove. Empty `document_ids` is a no-op.
    """
    if not document_ids:
        return
    documents = Base.metadata.tables["documents"]
    versions = Base.metadata.tables["document_versions"]
    chunks = Base.metadata.tables["chunks"]
    contradictions = Base.metadata.tables["contradictions"]
    version_ids = [
        int(r[0])
        for r in (
            await session.execute(
                select(versions.c.id).where(
                    versions.c.document_id.in_(document_ids),
                    versions.c.tenant_id == tenant,
                )
            )
        ).all()
    ]
    if version_ids:
        chunk_ids = [
            int(r[0])
            for r in (
                await session.execute(
                    select(chunks.c.id).where(
                        chunks.c.version_id.in_(version_ids),
                        chunks.c.tenant_id == tenant,
                    )
                )
            ).all()
        ]
        if chunk_ids:
            await session.execute(
                delete(contradictions).where(
                    contradictions.c.tenant_id == tenant,
                    contradictions.c.chunk_a_id.in_(chunk_ids)
                    | contradictions.c.chunk_b_id.in_(chunk_ids),
                )
            )
        await session.execute(
            delete(chunks).where(
                chunks.c.version_id.in_(version_ids),
                chunks.c.tenant_id == tenant,
            )
        )
        await session.execute(
            delete(versions).where(
                versions.c.document_id.in_(document_ids),
                versions.c.tenant_id == tenant,
            )
        )
    await session.execute(
        delete(documents).where(documents.c.tenant_id == tenant, documents.c.id.in_(document_ids))
    )


async def _delete_document_tree(session: AsyncSession, tenant: str, document_id: int) -> None:
    """Delete one document's contradictions/chunks/versions/doc explicitly.

    Delegates to `_delete_document_trees` (single-id batch); see there
    for why children are deleted explicitly before the document row.
    """
    await _delete_document_trees(session, tenant, [document_id])


def _purge_snapshot_files_sync(paths: list[str]) -> None:
    """Unlink snapshot files, confined to the snapshots tree (best-effort)."""
    from palimpsesto.config import settings

    root = (settings.data_dir / "snapshots").resolve()
    # Duplicate raw_paths (same snapshot referenced by several versions)
    # are resolved/unlinked once.
    for raw in dict.fromkeys(paths):
        try:
            target = Path(raw).resolve()
            if not target.is_relative_to(root):
                logger.warning("Skipping snapshot purge outside snapshots tree: %s", raw)
                continue
            target.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 - best-effort purge must never break commit
            logger.warning("Failed to purge snapshot file %s", raw, exc_info=True)


_PENDING_PURGE_KEY = "palimpsesto_pending_snapshot_purges"
_PENDING_PURGE_OUTCOME_KEY = "palimpsesto_pending_snapshot_purge_outcome"
_PENDING_PURGE_REGISTERED_KEY = "palimpsesto_pending_snapshot_purges_registered"


def _defer_snapshot_purge(session: AsyncSession, paths: list[str]) -> None:
    """Unlink snapshot files only after the caller's transaction commits.

    Erasure runs inside a caller-owned transaction that this module
    never commits, so unlinking immediately would destroy the files
    even when the transaction later rolls back (audit flush failure,
    failed commit, caller rollback) — leaving restored DB rows pointing
    at nonexistent ``raw_path``s. Instead the paths are queued on the
    session and unlinked from an ``after_commit`` listener; an
    ``after_rollback`` listener discards the queue so a rolled-back
    erasure keeps its files. Sessions without a real ORM sync session
    (test doubles) fall back to an immediate purge, matching their
    lack of transaction semantics.
    """
    if not paths:
        return
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    sync_session = getattr(session, "sync_session", None)
    if not isinstance(sync_session, Session):
        _purge_snapshot_files_sync(paths)
        return
    info = sync_session.info
    pending: list[str] = info.setdefault(_PENDING_PURGE_KEY, [])
    pending.extend(paths)
    if info.get(_PENDING_PURGE_REGISTERED_KEY):
        return
    info[_PENDING_PURGE_REGISTERED_KEY] = True

    def _after_commit(sess: Session) -> None:
        """Record that a (possibly nested) commit just happened."""
        sess.info[_PENDING_PURGE_OUTCOME_KEY] = "commit"

    def _after_rollback(sess: Session) -> None:
        """Record that a (possibly nested) rollback just happened."""
        sess.info[_PENDING_PURGE_OUTCOME_KEY] = "rollback"

    def _after_tx_end(sess: Session, transaction: Any) -> None:
        """Purge/clear the queue only when the OUTERMOST tx ends.

        Savepoint release/rollback also fire commit/rollback events
        (with ``transaction.nested`` set); acting then would purge
        files the outer transaction can still resurrect (or discard
        purges it may still commit). The outcome recorded by the
        commit/rollback handlers says which way the outermost
        transaction went.
        """
        if transaction.nested:
            return
        outcome = sess.info.pop(_PENDING_PURGE_OUTCOME_KEY, None)
        if outcome == "commit":
            queue: list[str] = list(sess.info.get(_PENDING_PURGE_KEY, []))
            sess.info[_PENDING_PURGE_KEY] = []
            if queue:
                _purge_snapshot_files_sync(queue)
        elif outcome == "rollback":
            sess.info[_PENDING_PURGE_KEY] = []

    event.listen(sync_session, "after_commit", _after_commit)
    event.listen(sync_session, "after_rollback", _after_rollback)
    event.listen(sync_session, "after_transaction_end", _after_tx_end)


async def erase_tenant(
    session: AsyncSession,
    tenant: str,
    *,
    actor: str,
    dry_run: bool = True,
    confirm: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Erase (or preview erasing) all of one tenant's data, audited.

    Counts are snapshotted *before* any delete and are the values
    returned and written to the audit log — they describe what was
    there, and are not re-verified after deletion. Applying deletes
    ``documents`` first (FK cascade removes versions → chunks →
    contradictions), then sweeps every other erasable table for
    residual tenant rows (e.g. orphans the cascade could not reach).
    ``audit_log`` itself is exempt and survives (``ERASE_EXEMPT``).
    Deletion + audit flush happen in the caller's transaction; this
    function never commits.

    Args:
        session: Session whose transaction performs the erasure.
        tenant: Tenant to erase.
        actor: Human/automation id recorded in the audit log.
        dry_run: When True (default) only counts rows, changes
            nothing, and the confirm token is not consulted.
        confirm: Must equal ``ERASE <tenant>`` exactly to apply.
        request_id: Optional correlation id for the audit row.

    Raises:
        ValueError: If applying (``dry_run=False``) without the exact
            confirmation token.

    Returns:
        Dry-run: counts with ``applied=False``. Applied: counts with
        ``applied=True`` and the audit row's ``audit_id``.
    """
    tables = erasable_tables()
    counts = await _count_tenant(session, tenant, tables)
    if dry_run:
        return {"dry_run": True, "tenant": tenant, "counts": counts, "applied": False}
    if confirm != f"ERASE {tenant}":
        raise ValueError(f"confirmation token required: 'ERASE {tenant}'")
    # documents cascades to versions -> chunks -> contradictions.
    documents = Base.metadata.tables["documents"]
    tenant_document_ids = [
        int(r[0])
        for r in (
            await session.execute(select(documents.c.id).where(documents.c.tenant_id == tenant))
        ).all()
    ]
    raw_paths = await _collect_raw_paths(session, tenant, tenant_document_ids)
    await session.execute(delete(documents).where(documents.c.tenant_id == tenant))
    # Any tenant rows left in derived tables (e.g. orphaned) are removed too.
    for name in tables:
        if name == "documents":
            continue
        table = Base.metadata.tables[name]
        await session.execute(delete(table).where(table.c.tenant_id == tenant))
    entry = await write_audit(
        session,
        tenant=tenant,
        actor=actor,
        action="erase",
        scope=f"tenant:{tenant}",
        counts=counts,
        request_id=request_id,
    )
    _defer_snapshot_purge(session, raw_paths)
    return {
        "dry_run": False,
        "tenant": tenant,
        "counts": counts,
        "applied": True,
        "audit_id": entry.id,
    }


async def erase_document(
    session: AsyncSession,
    tenant: str,
    document_id: int,
    *,
    actor: str,
    dry_run: bool = True,
    confirm: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Erase (or preview erasing) one document of one tenant, audited.

    Single-document counterpart of ``erase_tenant``: the existence
    check is tenant-scoped (a document id belonging to another tenant
    counts as missing), deletion relies on the ``documents`` FK cascade
    to remove its versions/chunks/contradictions, and the audit row is
    flushed into the caller's transaction (never committed here).
    Applying to a nonexistent document still succeeds and audits a
    count of 0 — the operation is idempotent by design.

    Args:
        session: Session whose transaction performs the erasure.
        tenant: Owning tenant the document must belong to.
        document_id: Document to erase.
        actor: Human/automation id recorded in the audit log.
        dry_run: When True (default) only reports whether the document
            exists (count 1/0), changes nothing.
        confirm: Must equal ``ERASE <tenant> <document_id>`` to apply.
        request_id: Optional correlation id for the audit row.

    Raises:
        ValueError: If applying without the exact confirmation token.

    Returns:
        Counts (``{"documents": 0|1}``); applied results also carry
        ``applied=True`` and the audit ``audit_id``.
    """
    documents = Base.metadata.tables["documents"]
    exists = (
        await session.execute(
            select(func.count())
            .select_from(documents)
            .where(documents.c.tenant_id == tenant, documents.c.id == document_id)
        )
    ).scalar_one()
    counts = {"documents": int(exists)}
    if dry_run:
        return {"dry_run": True, "tenant": tenant, "document_id": document_id, "counts": counts}
    if confirm != f"ERASE {tenant} {document_id}":
        raise ValueError(f"confirmation token required: 'ERASE {tenant} {document_id}'")
    raw_paths = await _collect_raw_paths(session, tenant, [document_id])
    await _delete_document_tree(session, tenant, document_id)
    entry = await write_audit(
        session,
        tenant=tenant,
        actor=actor,
        action="erase_document",
        scope=f"document:{document_id}",
        counts=counts,
        request_id=request_id,
    )
    _defer_snapshot_purge(session, raw_paths)
    return {
        "dry_run": False,
        "tenant": tenant,
        "document_id": document_id,
        "counts": counts,
        "applied": True,
        "audit_id": entry.id,
    }


async def retention_candidates(
    session: AsyncSession, tenant: str, older_than_days: int
) -> list[dict[str, Any]]:
    """List documents safe to retire: no version live at/after the cutoff.

    A document is a candidate only when it has at least one version
    (inner join groups per document), *every* version has a closed
    ``valid_to`` (``HAVING COUNT(valid_to) = COUNT(id)`` — an
    open-ended live version must never be retired just because an
    older version expired; plain ``MAX(valid_to)`` would ignore the
    NULL and wrongly propose it), and its latest ``valid_to``
    precedes ``cutoff = today - older_than_days``. This therefore
    also excludes documents that have *no* versions at all.

    Args:
        session: Session to query (tenant filter applied explicitly).
        tenant: Tenant whose documents are evaluated.
        older_than_days: Retention window in days; must be >= 0.

    Raises:
        ValueError: If ``older_than_days`` is negative or absurdly
            large (beyond 36500 days it only overflows date math).

    Returns:
        ``[{document_id, versions, last_valid_to}]`` for each candidate,
        ``last_valid_to`` stringified (ISO date) as stored.
    """
    if older_than_days < 0:
        raise ValueError("older_than_days must be >= 0")
    if older_than_days > 36500:
        raise ValueError("older_than_days must be <= 36500")
    cutoff = date.today() - timedelta(days=older_than_days)
    documents = Base.metadata.tables["documents"]
    versions = Base.metadata.tables["document_versions"]
    rows = (
        await session.execute(
            select(
                documents.c.id,
                func.count(versions.c.id).label("n_versions"),
                func.max(versions.c.valid_to).label("last_valid_to"),
            )
            .join(versions, versions.c.document_id == documents.c.id)
            .where(documents.c.tenant_id == tenant)
            .group_by(documents.c.id)
            .having(func.count(versions.c.valid_to) == func.count(versions.c.id))
        )
    ).all()
    return [
        {"document_id": int(r[0]), "versions": int(r[1]), "last_valid_to": str(r[2])}
        for r in rows
        if r[2] is not None and r[2] < cutoff
    ]


async def apply_retention(
    session: AsyncSession,
    tenant: str,
    older_than_days: int,
    *,
    actor: str,
    dry_run: bool = True,
    confirm: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Erase (or preview erasing) documents expired beyond the retention window.

    Candidates are recomputed at call time via
    ``retention_candidates`` (nothing is cached between the preview and
    the apply call), each is deleted tenant-scoped (FK cascade removes
    its versions/chunks/contradictions), and one audit row recording
    the number removed is flushed into the caller's transaction.
    ``removed`` counts candidates submitted for deletion, not rows the
    database confirms deleted.

    Args:
        session: Session whose transaction performs the erasure.
        tenant: Tenant whose expired documents are retired.
        older_than_days: Retention window in days; must be >= 0.
        actor: Human/automation id recorded in the audit log.
        dry_run: When True (default) returns the candidate list and
            changes nothing; the confirm token is not consulted.
        confirm: Must equal ``RETENTION <tenant> <older_than_days>``.
        request_id: Optional correlation id for the audit row.

    Raises:
        ValueError: If ``older_than_days`` is negative, or if applying
            without the exact confirmation token.

    Returns:
        Dry-run: candidate list with ``applied=False``. Applied:
        ``removed`` count with ``applied=True`` and ``audit_id``.
    """
    candidates = await retention_candidates(session, tenant, older_than_days)
    if dry_run:
        return {"dry_run": True, "tenant": tenant, "candidates": candidates, "applied": False}
    if confirm != f"RETENTION {tenant} {older_than_days}":
        raise ValueError(f"confirmation token required: 'RETENTION {tenant} {older_than_days}'")
    raw_paths = await _collect_raw_paths(
        session, tenant, [int(c["document_id"]) for c in candidates]
    )
    await _delete_document_trees(session, tenant, [int(c["document_id"]) for c in candidates])
    removed = len(candidates)
    entry = await write_audit(
        session,
        tenant=tenant,
        actor=actor,
        action="retention",
        scope=f"older_than_days:{older_than_days}",
        counts={"documents": removed},
        request_id=request_id,
    )
    _defer_snapshot_purge(session, raw_paths)
    return {
        "dry_run": False,
        "tenant": tenant,
        "removed": removed,
        "applied": True,
        "audit_id": entry.id,
    }

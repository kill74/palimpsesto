"""Tenant-scoped data lifecycle: export, erasure, retention and audit log.

Technical controls only — **not** a GDPR/compliance claim. Destructive
operations default to dry-run and require an explicit confirmation token;
every applied operation appends to the append-only `audit_log`.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, TextIO

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.db.models import AuditLog, Base

# Tables intentionally NOT erased (with a written reason). The registry test
# fails if a future tenant table is neither erased nor listed here.
ERASE_EXEMPT: dict[str, str] = {
    "audit_log": "append-only accountability record; erasing it would defeat the audit trail",
}
# Export covers every tenant-scoped table (including audit_log).
EXPORT_EXEMPT: dict[str, str] = {}


def _tenant_tables(exempt: dict[str, str]) -> list[str]:
    """Tenant-scoped tables from ORM metadata, minus the explicitly exempt ones."""
    return sorted(
        name
        for name, table in Base.metadata.tables.items()
        if "tenant_id" in table.columns and name not in exempt
    )


def erasable_tables() -> list[str]:
    """Tenant tables that erasure must cover."""
    return _tenant_tables(ERASE_EXEMPT)


def exportable_tables() -> list[str]:
    """Tenant tables that export must cover."""
    return _tenant_tables(EXPORT_EXEMPT)


def _json_default(value: Any) -> Any:
    """Serialize DB values not natively JSON (dates, vectors, ...)."""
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
    """Append one audit entry (no content, no secrets). Flushed, not committed."""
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
    """Stream a tenant's data as JSONL and return a manifest with SHA-256.

    Uses `session.stream` so memory stays bounded by one row.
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
        async for row in result:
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
        manifest["tables"][name] = count
        total += count
    manifest["rows"] = total
    manifest["sha256"] = hasher.hexdigest()
    return manifest


async def _count_tenant(session: AsyncSession, tenant: str, tables: list[str]) -> dict[str, int]:
    """Row counts per tenant table (used for dry-run reports)."""
    counts: dict[str, int] = {}
    for name in tables:
        table = Base.metadata.tables[name]
        counts[name] = int(
            (
                await session.execute(
                    select(func.count()).select_from(table).where(table.c.tenant_id == tenant)
                )
            ).scalar_one()
        )
    return counts


async def erase_tenant(
    session: AsyncSession,
    tenant: str,
    *,
    actor: str,
    dry_run: bool = True,
    confirm: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Hard-delete a tenant's documents and derived rows (cascade), audited.

    Args:
        session: Tenant-scoped session.
        tenant: Tenant to erase.
        actor: Human/automation id performing it.
        dry_run: When True (default) only counts, changes nothing.
        confirm: Must equal `ERASE <tenant>` to apply.
        request_id: Optional correlation id.

    Raises:
        ValueError: If applying without the exact confirmation token.

    Returns:
        Counts and whether it was applied (or the audit id).
    """
    tables = erasable_tables()
    counts = await _count_tenant(session, tenant, tables)
    if dry_run:
        return {"dry_run": True, "tenant": tenant, "counts": counts, "applied": False}
    if confirm != f"ERASE {tenant}":
        raise ValueError(f"confirmation token required: 'ERASE {tenant}'")
    # documents cascades to versions -> chunks -> contradictions.
    documents = Base.metadata.tables["documents"]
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
    """Hard-delete one document (and cascaded rows), audited. Dry-run default."""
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
    await session.execute(
        delete(documents).where(documents.c.tenant_id == tenant, documents.c.id == document_id)
    )
    entry = await write_audit(
        session,
        tenant=tenant,
        actor=actor,
        action="erase_document",
        scope=f"document:{document_id}",
        counts=counts,
        request_id=request_id,
    )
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
    """Documents whose every version expired before the cutoff (safe to retire).

    A document is only a candidate when it has versions and *all* of them have
    `valid_to < cutoff` (fully superseded/expired); a document with any live
    version is never proposed.
    """
    if older_than_days < 0:
        raise ValueError("older_than_days must be >= 0")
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
    """Erase documents that are fully expired beyond the retention window."""
    candidates = await retention_candidates(session, tenant, older_than_days)
    if dry_run:
        return {"dry_run": True, "tenant": tenant, "candidates": candidates, "applied": False}
    if confirm != f"RETENTION {tenant} {older_than_days}":
        raise ValueError(f"confirmation token required: 'RETENTION {tenant} {older_than_days}'")
    documents = Base.metadata.tables["documents"]
    removed = 0
    for candidate in candidates:
        await session.execute(
            delete(documents).where(
                documents.c.tenant_id == tenant, documents.c.id == candidate["document_id"]
            )
        )
        removed += 1
    entry = await write_audit(
        session,
        tenant=tenant,
        actor=actor,
        action="retention",
        scope=f"older_than_days:{older_than_days}",
        counts={"documents": removed},
        request_id=request_id,
    )
    return {
        "dry_run": False,
        "tenant": tenant,
        "removed": removed,
        "applied": True,
        "audit_id": entry.id,
    }

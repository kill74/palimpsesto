"""Data lifecycle (export/erase/retention/audit) tests.

The registry test is pure. The rest need real Postgres (RLS + append-only
trigger), so they are `integration` and skipped when unreachable.
"""

from __future__ import annotations

import hashlib
import io
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from palimpsesto.data_lifecycle import (
    ERASE_EXEMPT,
    EXPORT_EXEMPT,
    apply_retention,
    erasable_tables,
    erase_document,
    erase_tenant,
    export_tenant,
    exportable_tables,
    retention_candidates,
)
from palimpsesto.db.models import Base
from palimpsesto.db.session import db
from tests.conftest import skip_or_fail_db

pytestmark = pytest.mark.integration

MIGRATOR_URL = "postgresql+asyncpg://migrator:migrator_dev@localhost:5432/palimpsesto"


def test_every_tenant_table_is_covered() -> None:
    """A future tenant table cannot be forgotten by erasure/export."""
    tenant_tables = {
        name for name, table in Base.metadata.tables.items() if "tenant_id" in table.columns
    }
    assert tenant_tables == set(erasable_tables()) | set(ERASE_EXEMPT)
    assert tenant_tables == set(exportable_tables()) | set(EXPORT_EXEMPT)


@pytest.fixture
async def pg() -> bool:
    """Skip when Postgres is unreachable (same contract as other RLS tests)."""
    try:
        async with db.engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        skip_or_fail_db("no real database available")
    return True


async def _seed() -> None:
    """Two tenants with one document/version/chunk each (as migrator)."""
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE documents CASCADE"))
            # Append-only is now enforced against TRUNCATE too
            # (statement trigger, migration 012); the owner still
            # resets the fixture by disabling it inside this tx.
            await conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_truncate"))
            await conn.execute(text("TRUNCATE audit_log RESTART IDENTITY"))
            await conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_truncate"))
            for tenant, valid_to in (("tenant-a", date(2020, 1, 1)), ("tenant-b", None)):
                doc_id = (
                    await conn.execute(
                        text(
                            "INSERT INTO documents (title, tenant_id) VALUES (:t, :t) RETURNING id"
                        ),
                        {"t": tenant},
                    )
                ).scalar_one()
                version_id = (
                    await conn.execute(
                        text(
                            "INSERT INTO document_versions "
                            "(document_id, version_no, content_hash, valid_from, valid_to, tenant_id, status) "
                            "VALUES (:d, 1, :h, :vf, :vt, :t, 'vigente') RETURNING id"
                        ),
                        {
                            "d": doc_id,
                            "h": "a" * 64,
                            "vf": date(2019, 1, 1),
                            "vt": valid_to,
                            "t": tenant,
                        },
                    )
                ).scalar_one()
                await conn.execute(
                    text(
                        "INSERT INTO chunks (version_id, section, position, text, tenant_id) "
                        "VALUES (:v, 's', 1, 'texto', :t)"
                    ),
                    {"v": version_id, "t": tenant},
                )
    finally:
        await engine.dispose()


async def test_export_streams_jsonl_with_manifest(pg: bool) -> None:
    await _seed()
    buffer = io.StringIO()
    async with db.session(tenant_id="tenant-a") as session:
        manifest = await export_tenant(session, "tenant-a", buffer)
    text_out = buffer.getvalue()
    assert manifest["tenant"] == "tenant-a"
    assert manifest["tables"]["documents"] == 1
    assert manifest["tables"]["document_versions"] == 1
    assert manifest["sha256"] == hashlib.sha256(text_out.encode("utf-8")).hexdigest()
    assert '"tenant-a"' in text_out and '"tenant-b"' not in text_out


async def test_erase_dry_run_then_apply_is_audited_and_isolated(pg: bool) -> None:
    await _seed()
    async with db.session(tenant_id="tenant-a") as session:
        dry = await erase_tenant(session, "tenant-a", actor="human-ops")
        assert dry["dry_run"] is True
        assert dry["counts"]["documents"] == 1
        with pytest.raises(ValueError, match="confirmation token"):
            await erase_tenant(session, "tenant-a", actor="human-ops", dry_run=False)
        applied = await erase_tenant(
            session, "tenant-a", actor="human-ops", dry_run=False, confirm="ERASE tenant-a"
        )
        assert applied["applied"] is True and applied["audit_id"]
        await session.commit()
    async with db.session(tenant_id="tenant-a") as session:
        remaining = (await session.execute(text("SELECT count(*) FROM documents"))).scalar()
    async with db.session(tenant_id="tenant-b") as session:
        other = (await session.execute(text("SELECT count(*) FROM documents"))).scalar()
    assert remaining == 0
    assert other == 1  # tenant B untouched
    async with db.session(tenant_id="tenant-a") as session:
        audit = (await session.execute(text("SELECT count(*) FROM audit_log"))).scalar()
    assert audit == 1


async def test_erase_is_idempotent(pg: bool) -> None:
    await _seed()
    async with db.session(tenant_id="tenant-a") as session:
        await erase_tenant(
            session, "tenant-a", actor="ops", dry_run=False, confirm="ERASE tenant-a"
        )
        await session.commit()
    async with db.session(tenant_id="tenant-a") as session:
        second = await erase_tenant(
            session, "tenant-a", actor="ops", dry_run=False, confirm="ERASE tenant-a"
        )
    assert second["counts"]["documents"] == 0


async def test_erase_document(pg: bool) -> None:
    await _seed()
    async with db.session(tenant_id="tenant-a") as session:
        doc_id = (await session.execute(text("SELECT id FROM documents"))).scalar_one()
        dry = await erase_document(session, "tenant-a", int(doc_id), actor="ops")
        assert dry["dry_run"] is True
        applied = await erase_document(
            session,
            "tenant-a",
            int(doc_id),
            actor="ops",
            dry_run=False,
            confirm=f"ERASE tenant-a {doc_id}",
        )
        assert applied["applied"] is True
        await session.commit()


async def test_retention_only_expired_documents(pg: bool) -> None:
    await _seed()  # tenant-a expired (valid_to 2020), tenant-b live
    async with db.session(tenant_id="tenant-a") as session:
        candidates = await retention_candidates(session, "tenant-a", older_than_days=30)
        assert len(candidates) == 1
        dry = await apply_retention(session, "tenant-a", 30, actor="ops")
        assert dry["dry_run"] is True
        applied = await apply_retention(
            session, "tenant-a", 30, actor="ops", dry_run=False, confirm="RETENTION tenant-a 30"
        )
        assert applied["removed"] == 1
        await session.commit()
    async with db.session(tenant_id="tenant-b") as session:
        assert (await retention_candidates(session, "tenant-b", older_than_days=30)) == []


async def test_audit_log_is_append_only_for_app(pg: bool) -> None:
    from sqlalchemy.exc import DBAPIError

    await _seed()
    async with db.session(tenant_id="tenant-a") as session:
        await erase_tenant(
            session, "tenant-a", actor="ops", dry_run=False, confirm="ERASE tenant-a"
        )
        await session.commit()
    async with db.session(tenant_id="tenant-a") as session:
        with pytest.raises(DBAPIError):
            await session.execute(text("UPDATE audit_log SET actor = 'attacker'"))
            await session.flush()
        await session.rollback()

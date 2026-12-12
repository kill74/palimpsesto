"""Unit tests for data lifecycle control flow with a fake session.

The real DB behaviour (RLS, cascades, append-only audit) lives in
`test_data_lifecycle.py` (integration). These tests pin the pure logic:
dry-run reports, confirmation tokens, table registry, JSON serialisation and
retention filtering without needing Postgres.
"""

from __future__ import annotations

import hashlib
import io
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest

from palimpsesto.data_lifecycle import (
    _count_tenant,
    _delete_document_trees,
    _json_default,
    _tenant_tables,
    apply_retention,
    erasable_tables,
    erase_document,
    erase_tenant,
    export_tenant,
    exportable_tables,
    retention_candidates,
    write_audit,
)
from palimpsesto.db.models import Base


class _Result:
    def __init__(self, *, scalar: Any = None, rows: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one(self) -> Any:
        return self._scalar

    def all(self) -> list[Any]:
        return self._rows


class _Row:
    def __init__(self, mapping: dict[str, Any]) -> None:
        self._mapping = mapping


class _FakeSession:
    def __init__(
        self,
        *,
        counts: int = 1,
        retention_rows: list[Any] | None = None,
        stream_rows: list[_Row] | None = None,
    ) -> None:
        self.counts = counts
        self.retention_rows = retention_rows or []
        self.stream_rows = stream_rows or []
        self.executed: list[Any] = []
        self.added: list[Any] = []
        self.flushed = 0
        self._stream_calls = 0

    async def execute(self, statement: Any, *_a: Any, **_k: Any) -> _Result:
        self.executed.append(statement)
        lowered = str(statement).lower()
        if "union all" in lowered:
            return _Result(rows=[(name, self.counts) for name in erasable_tables()])
        if "max(" in lowered or "count(document_versions" in lowered:
            return _Result(rows=self.retention_rows)
        return _Result(scalar=self.counts)

    async def stream(self, statement: Any) -> Any:
        self.executed.append(statement)
        rows = self.stream_rows if self._stream_calls == 0 else []
        self._stream_calls += 1

        async def _iter() -> Any:
            for row in rows:
                yield row

        return _iter()

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = 7


def test_table_registry_is_derived_from_metadata() -> None:
    tenant_tables = {
        name for name, table in Base.metadata.tables.items() if "tenant_id" in table.columns
    }
    assert set(erasable_tables()) <= tenant_tables
    assert set(exportable_tables()) == tenant_tables
    assert _tenant_tables({}) == sorted(tenant_tables)


def test_json_default_serialises_db_values() -> None:
    assert _json_default(date(2024, 1, 2)) == "2024-01-02"
    assert _json_default(datetime(2024, 1, 2, 3, 4, 5)) == "2024-01-02T03:04:05"  # noqa: DTZ001 - naive value is the point
    assert _json_default(Decimal("1.50")) == "1.50"
    assert _json_default(b"\x01\xff") == "01ff"
    assert _json_default(memoryview(b"\x0a")) == "0a"
    assert _json_default({"a": 1}) == "{'a': 1}"


async def test_write_audit_flushes_without_content() -> None:
    session = _FakeSession()
    entry = await write_audit(
        session,  # type: ignore[arg-type]
        tenant="t",
        actor="ops",
        action="erase",
        scope="tenant:t",
        counts={"documents": 1},
        request_id="req-1",
    )
    assert entry.tenant_id == "t" and entry.actor == "ops"
    assert entry.counts == {"documents": 1} and entry.request_id == "req-1"
    assert session.flushed == 1 and session.added == [entry]


async def test_export_streams_jsonl_with_manifest() -> None:
    session = _FakeSession(stream_rows=[_Row({"id": 1, "tenant_id": "t"})])
    buffer = io.StringIO()
    manifest = await export_tenant(session, "t", buffer)  # type: ignore[arg-type]
    text_out = buffer.getvalue()
    assert manifest["tenant"] == "t" and manifest["rows"] == 1
    assert manifest["sha256"] == hashlib.sha256(text_out.encode("utf-8")).hexdigest()
    assert '"table"' in text_out and '"tenant_id": "t"' in text_out
    # every exportable table is reported, even when empty
    assert set(manifest["tables"]) == set(exportable_tables())


async def test_erase_tenant_dry_run_then_token_then_apply() -> None:
    session = _FakeSession(counts=2)
    dry = await erase_tenant(session, "t", actor="ops")  # type: ignore[arg-type]
    assert dry["dry_run"] is True and dry["applied"] is False
    assert dry["counts"]["documents"] == 2
    assert not [s for s in session.executed if str(s).upper().startswith("DELETE")]  # counts only

    with pytest.raises(ValueError, match="confirmation token"):
        await erase_tenant(session, "t", actor="ops", dry_run=False)

    applied = await erase_tenant(
        session, "t", actor="ops", dry_run=False, confirm="ERASE t", request_id="r"
    )
    assert applied["applied"] is True and applied["audit_id"] == 7
    deletes = [s for s in session.executed if str(s).upper().startswith("DELETE")]
    assert len(deletes) == len(erasable_tables())  # documents + each other tenant table


async def test_erase_document_dry_run_then_token_then_apply() -> None:
    session = _FakeSession(counts=1)
    dry = await erase_document(session, "t", 5, actor="ops")  # type: ignore[arg-type]
    assert dry == {"dry_run": True, "tenant": "t", "document_id": 5, "counts": {"documents": 1}}

    with pytest.raises(ValueError, match="confirmation token"):
        await erase_document(session, "t", 5, actor="ops", dry_run=False)

    applied = await erase_document(session, "t", 5, actor="ops", dry_run=False, confirm="ERASE t 5")
    assert applied["applied"] is True and applied["audit_id"] == 7


async def test_retention_rejects_negative_window() -> None:
    with pytest.raises(ValueError, match="older_than_days"):
        await retention_candidates(_FakeSession(), "t", -1)  # type: ignore[arg-type]


async def test_retention_only_proposes_fully_expired_documents() -> None:
    session = _FakeSession(
        retention_rows=[
            (1, 2, date(2000, 1, 1)),  # fully expired -> candidate
            (2, 1, None),  # live version -> never
            (3, 4, date(2099, 1, 1)),  # still valid -> never
        ]
    )
    candidates = await retention_candidates(session, "t", 30)  # type: ignore[arg-type]
    assert candidates == [{"document_id": 1, "versions": 2, "last_valid_to": "2000-01-01"}]


async def test_apply_retention_dry_run_then_token_then_apply() -> None:
    session = _FakeSession(retention_rows=[(1, 2, date(2000, 1, 1)), (2, 1, date(2001, 1, 1))])
    dry = await apply_retention(session, "t", 30, actor="ops")  # type: ignore[arg-type]
    assert dry["dry_run"] is True and len(dry["candidates"]) == 2

    with pytest.raises(ValueError, match="confirmation token"):
        await apply_retention(session, "t", 30, actor="ops", dry_run=False)

    applied = await apply_retention(
        session, "t", 30, actor="ops", dry_run=False, confirm="RETENTION t 30"
    )
    assert applied["removed"] == 2 and applied["audit_id"] == 7
    deletes = [s for s in session.executed if str(s).upper().startswith("DELETE")]
    # Batched tree delete: fake returns no version rows, so only the
    # single documents DELETE runs for both candidates.
    assert len(deletes) == 1


async def test_delete_document_trees_empty_ids_noop() -> None:
    session = _FakeSession()
    await _delete_document_trees(session, "t", [])  # type: ignore[arg-type]
    assert session.executed == []


async def test_count_tenant_empty_tables_short_circuits() -> None:
    session = _FakeSession()
    assert await _count_tenant(session, "t", []) == {}  # type: ignore[arg-type]
    assert session.executed == []

"""Coverage-targeted tests for db/session, db/models, data_lifecycle, config.

Each test pins a branch the baseline suites missed: defensive listener
edges (non-Select statements, elements whose ``.columns`` raises, global
tables in bulk DML / inserts, compound/exists/subquery selects),
``rebind_rls_tenant`` no-op paths, SQLite FK pragma enablement, snapshot
purge confinement/failure/deferral edges, document-tree deletion shapes,
the remaining config validator branches, and the last model ``__repr__``s.
All hermetic: in-memory/file SQLite, fake sessions, or AsyncMock sessions.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, exists, func, select, text, union_all, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from palimpsesto.config import Settings, settings
from palimpsesto.data_lifecycle import (
    _PENDING_PURGE_KEY,
    _collect_raw_paths,
    _defer_snapshot_purge,
    _delete_document_tree,
    _purge_snapshot_files_sync,
    export_tenant,
    retention_candidates,
)
from palimpsesto.db.models import (
    AuditLog,
    Base,
    Chunk,
    Contradiction,
    Document,
    DocumentVersion,
    EvalRun,
    SharePointSyncState,
)
from palimpsesto.db.session import (
    Database,
    _tenant_scope_selects,
    get_sync_engine,
    rebind_rls_tenant,
)

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


async def _seed_docs(session: Any, *specs: tuple[str, str]) -> dict[str, int]:
    """Insert documents with explicit tenants on an *unscoped* session.

    Seeding must happen before any tenant is bound to the session, or the
    insert-fill listener would overwrite the explicit tenant ids.
    """
    ids: dict[str, int] = {}
    for title, tenant in specs:
        doc = Document(title=title, tenant_id=tenant)
        session.add(doc)
        await session.flush()
        ids[title] = int(doc.id)
    return ids


def _bind(session: Any, tenant: str) -> None:
    session.info["tenant_id"] = tenant


# ---------------------------------------------------------------------------
# models __repr__s
# ---------------------------------------------------------------------------


def test_models_remaining_reprs() -> None:
    assert (
        repr(AuditLog(id=3, action="erase", tenant_id="tenant-a"))
        == "<AuditLog(id=3, action='erase', tenant='tenant-a')>"
    )
    assert (
        repr(SharePointSyncState(tenant_id="tenant-a", drive_id="drive-1"))
        == "<SharePointSyncState(tenant='tenant-a', drive='drive-1')>"
    )
    assert repr(EvalRun(id=9, git_sha="abc123")) == "<EvalRun(id=9, git_sha='abc123')>"


# ---------------------------------------------------------------------------
# tenant listener: defensive branches
# ---------------------------------------------------------------------------


def test_tenant_scope_skips_non_select_statement() -> None:
    """A select-flagged state carrying a non-Select statement is left alone."""
    state = SimpleNamespace(
        session=SimpleNamespace(info={"tenant_id": "tenant-a"}),
        is_update=False,
        is_delete=False,
        is_select=True,
        statement=text("SELECT 1"),
    )
    _tenant_scope_selects(state)  # type: ignore[arg-type]
    assert str(state.statement) == "SELECT 1"


async def test_tenant_scope_compound_select(session: Any) -> None:
    await _seed_docs(session, ("Doc A", "tenant-a"), ("Doc B", "tenant-b"))
    _bind(session, "tenant-a")

    stmt = union_all(select(Document), select(Document))
    rows = (await session.execute(stmt)).all()

    # both UNION arms are tenant-a only; tenant-b rows never leak
    assert len(rows) == 2
    assert all(row[1] == "Doc A" and row[2] == "tenant-a" for row in rows)


async def test_tenant_scope_exists_and_subquery(session: Any) -> None:
    await _seed_docs(session, ("Doc A", "tenant-a"), ("Doc B", "tenant-b"))
    _bind(session, "tenant-b")

    # EXISTS subquery is scoped too: tenant-a's title must not be visible,
    # so the exists() is false and tenant-b sees no documents through it.
    # (The ScalarSelect element also exercises the listener's guard for
    # elements whose ``.columns`` access raises InvalidRequestError.)
    exists_stmt = select(Document).where(exists(select(1).where(Document.title == "Doc A")))
    assert (await session.execute(exists_stmt)).scalars().all() == []

    # Subquery count: only tenant-b's own document is counted.
    subquery = select(Document).subquery()
    count = (await session.execute(select(func.count()).select_from(subquery))).scalar_one()
    assert count == 1


async def test_bulk_dml_on_eval_runs_is_tenant_scoped(session: Any) -> None:
    """Bulk UPDATE/DELETE on eval_runs (tenant-scoped since 013): filter added."""
    run_a = EvalRun(config_json="{}", metrics_json="{}", tenant_id="tenant-a")
    run_b = EvalRun(config_json="{}", metrics_json="{}", tenant_id="tenant-b")
    session.add_all([run_a, run_b])
    await session.flush()  # unscoped seed: explicit tenants kept
    await _seed_docs(session, ("Doc B", "tenant-b"))

    _bind(session, "tenant-a")
    updated = await session.execute(update(EvalRun).values(config_json="changed"))
    assert updated.rowcount == 1  # only tenant-a's eval run
    deleted = await session.execute(delete(EvalRun))
    assert deleted.rowcount == 1  # only tenant-a's eval run

    # ...while bulk DML on a tenant table stays scoped to the session tenant.
    deleted_other = await session.execute(delete(Document).where(Document.title == "Doc B"))
    assert deleted_other.rowcount == 0

    session.expire_all()
    remaining = (await session.execute(select(EvalRun))).scalars().all()
    assert remaining == []  # tenant-b's eval run is invisible here

    # The other tenant's row survived untouched: unbind and look again.
    del session.info["tenant_id"]
    session.expire_all()
    survivors = (await session.execute(select(EvalRun))).scalars().all()
    assert [r.id for r in survivors] == [run_b.id]
    assert survivors[0].config_json == "{}"


async def test_insert_fill_stamps_eval_run(session: Any) -> None:
    """Scoped insert of an EvalRun is stamped with the session tenant."""
    _bind(session, "tenant-a")
    run = EvalRun(config_json="{}", metrics_json="{}")
    session.add(run)
    await session.flush()

    assert run.tenant_id == "tenant-a"
    rows = (await session.execute(select(EvalRun))).scalars().all()
    assert [r.id for r in rows] == [run.id]


async def test_insert_fill_overwrite_warns(session: Any, caplog: pytest.LogCaptureFixture) -> None:
    _bind(session, "tenant-a")
    doc = Document(title="Explícito", tenant_id="tenant-b")
    same = Document(title="Correto", tenant_id="tenant-a")
    unset = Document(title="Sem tenant")
    session.add_all([doc, same, unset])
    with caplog.at_level("WARNING", logger="palimpsesto.db.session"):
        await session.flush()
    # foreign tenant overwritten + warned; matching tenant untouched;
    # unset filled — all three insert-fill branches in one flush
    assert doc.tenant_id == "tenant-a"
    assert same.tenant_id == "tenant-a"
    assert unset.tenant_id == "tenant-a"
    assert any("overwriting explicit tenant_id" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# Database: SQLite FK pragma + get_sync_engine
# ---------------------------------------------------------------------------


async def test_database_sqlite_enables_foreign_keys(tmp_path: Path) -> None:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'fk.db'}")
    try:
        await database.create_all()
        async with database.session(tenant_id="tenant-a") as session:
            pragma = (await session.execute(text("PRAGMA foreign_keys"))).scalar()
            assert pragma == 1  # _enable_sqlite_fk listener ran on connect

        # FK enforcement is real: a version pointing at a missing document fails.
        with pytest.raises(IntegrityError):
            async with database.session(tenant_id="tenant-a") as session:
                session.add(
                    DocumentVersion(
                        document_id=999_999,
                        version_no=1,
                        content_hash="c" * 64,
                        valid_from=date(2020, 1, 1),
                    )
                )
                await session.flush()
    finally:
        await database.close()


async def test_sqlite_fk_listener_enables_pragma_on_real_connection(
    tmp_path: Path,
) -> None:
    """Invoke the registered connect listener directly on a real sqlite3 conn.

    (Via aiosqlite the listener runs on the DBAPI thread, which coverage
    does not trace with this project's config; calling the registered
    listener here pins both the behaviour and the lines.)
    """
    import sqlite3

    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'fk2.db'}")
    try:
        listeners = database.engine.sync_engine.pool.dispatch.connect.listeners  # type: ignore[attr-defined]
        listener = next(
            fn for fn in listeners if getattr(fn, "__name__", "") == "_enable_sqlite_fk"
        )
        conn = sqlite3.connect(":memory:")
        try:
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 0
            listener(conn, None)  # noqa: ARG005 - connect listener signature
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        finally:
            conn.close()
    finally:
        await database.close()


async def test_database_session_binds_rls_when_dialect_forced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Database.session() calls _bind_rls_tenant only when rls_dialect is set."""
    from palimpsesto.db import session as session_mod

    bound: list[tuple[Any, str]] = []

    async def _fake_bind(sess: Any, tenant: str) -> None:
        bound.append((sess, tenant))

    monkeypatch.setattr(session_mod, "_bind_rls_tenant", _fake_bind)
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'rls.db'}")
    database.rls_dialect = True  # force the PostgreSQL branch on a sqlite engine
    try:
        async with database.session(tenant_id="tenant-z") as session:
            assert session.info["tenant_id"] == "tenant-z"
        assert bound and bound[0][1] == "tenant-z"
        # default tenant fallback also goes through the bind
        bound.clear()
        async with database.session() as session:
            assert session.info["tenant_id"]
        assert bound and bound[0][1] == session.info["tenant_id"]
    finally:
        await database.close()


async def test_database_sqlite_memory_session_works() -> None:
    database = Database("sqlite+aiosqlite:///:memory:")
    try:
        await database.create_all()
        async with database.session(tenant_id="tenant-a") as session:
            assert (await session.execute(text("SELECT 1"))).scalar() == 1
    finally:
        await database.close()


def test_get_sync_engine_maps_asyncpg_to_psycopg2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # capture the URL instead of building a real engine: the conversion
    # itself (asyncpg -> psycopg2, never bare postgresql://) is under test.
    from palimpsesto.db import session as session_mod

    seen: list[str] = []

    class _FakeEngine:
        def dispose(self) -> None:
            pass

    def _fake_create_engine(url: str, **_kwargs: Any) -> _FakeEngine:
        seen.append(url)
        return _FakeEngine()

    monkeypatch.setattr(session_mod, "create_engine", _fake_create_engine)
    for async_url in (
        "postgresql+asyncpg://u:p@host:5432/db",
        "postgresql+psycopg2://u:p@host:5432/db",
        "sqlite:///:memory:",
    ):
        get_sync_engine(async_url)  # type: ignore[attr-defined]
    assert seen == [
        "postgresql+psycopg2://u:p@host:5432/db",
        "postgresql+psycopg2://u:p@host:5432/db",
        "sqlite:///:memory:",
    ]


# ---------------------------------------------------------------------------
# rebind_rls_tenant: every no-op path + the real PostgreSQL bind
# ---------------------------------------------------------------------------


async def test_rebind_no_sync_session_is_noop() -> None:
    # test doubles without a sync_session have no GUC to rebind
    await rebind_rls_tenant(SimpleNamespace())  # type: ignore[arg-type]
    await rebind_rls_tenant(SimpleNamespace(sync_session=None))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "info",
    [
        {},  # missing tenant
        {"tenant_id": None},
        {"tenant_id": 123},  # non-string tenant counts as unscoped
    ],
)
async def test_rebind_unscoped_session_is_noop(info: dict[str, Any]) -> None:
    sync_session = SimpleNamespace(info=info)
    await rebind_rls_tenant(SimpleNamespace(sync_session=sync_session))  # type: ignore[arg-type]


async def test_rebind_without_bind_is_noop() -> None:
    sync_session = SimpleNamespace(
        info={"tenant_id": "tenant-a"},
        get_bind=lambda: None,
    )
    await rebind_rls_tenant(SimpleNamespace(sync_session=sync_session))  # type: ignore[arg-type]


async def test_rebind_non_postgresql_bind_is_noop() -> None:
    sync_session = SimpleNamespace(
        info={"tenant_id": "tenant-a"},
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")),
    )
    # must not touch execute on the async session at all
    session = SimpleNamespace(sync_session=sync_session, execute=AsyncMock())
    await rebind_rls_tenant(session)  # type: ignore[arg-type]
    session.execute.assert_not_awaited()


async def test_rebind_postgresql_rebinds_guc() -> None:
    sync_session = SimpleNamespace(
        info={"tenant_id": "tenant-a"},
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
    )
    session = AsyncMock()
    session.sync_session = sync_session

    await rebind_rls_tenant(session)

    session.execute.assert_awaited_once()
    statement = session.execute.await_args.args[0]
    from sqlalchemy.dialects import postgresql

    compiled = statement.compile(dialect=postgresql.dialect())
    assert "set_config" in str(compiled)
    params = list(compiled.params.values())
    assert "app.tenant_id" in params and "tenant-a" in params and True in params


# ---------------------------------------------------------------------------
# config validators: remaining branches
# ---------------------------------------------------------------------------


def _settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_environment_prod_alias_normalizes_to_production() -> None:
    # case/whitespace + "prod" alias must land on exactly "production"
    s = _settings(environment=" Prod ", cors_origins=["https://app.example"])
    assert s.environment == "production"
    s2 = _settings(environment="PRODUCTION", cors_origins=["https://app.example"])
    assert s2.environment == "production"


def test_environment_empty_string_fails_literal() -> None:
    # empty must fail loudly, not silently downgrade to development
    with pytest.raises(ValueError, match="environment"):
        _settings(environment="   ")


def test_enum_validators_pass_through_non_strings() -> None:
    # direct calls pin the mode="before" passthrough branches (line *_return value)
    sentinel = 123
    assert Settings._normalize_environment(sentinel) == sentinel  # type: ignore[arg-type]
    assert Settings._normalize_enum_strings(sentinel) == sentinel  # type: ignore[arg-type]
    assert Settings._normalize_log_level(sentinel) == sentinel  # type: ignore[arg-type]
    assert Settings._reject_empty_data_dir(sentinel) == sentinel  # type: ignore[arg-type]
    assert Settings._normalize_environment(None) is None
    assert Settings._normalize_enum_strings(None) is None
    assert Settings._normalize_log_level(None) is None


def test_enum_validators_reject_bad_values_via_settings() -> None:
    with pytest.raises(ValueError, match="log_level must be"):
        _settings(log_level="verbose")
    with pytest.raises(ValueError, match="Input should be"):
        _settings(auth_mode="bogus-mode")


def test_data_dir_empty_string_rejected() -> None:
    with pytest.raises(ValueError, match="data_dir must not be empty"):
        _settings(data_dir="   ")


@pytest.mark.parametrize(
    "bad_tenant",
    [
        "a..b",  # matches the char class but contains ".."
        "../evil",  # traversal
        "a/b",  # path separator
        "-leading-dash",  # must start alphanumeric
        "",  # empty
    ],
)
def test_default_tenant_traversal_shapes_rejected(bad_tenant: str) -> None:
    with pytest.raises(ValueError, match="default_tenant must be a single segment"):
        _settings(default_tenant=bad_tenant)


def test_default_tenant_valid_shapes_accepted() -> None:
    for good in ("default", "tenant-1", "a.b_c9", "A0"):
        assert _settings(default_tenant=good).default_tenant == good


@pytest.mark.parametrize(
    "bad_url",
    [
        "ftp://ollama.example:11434",  # wrong scheme
        "localhost:11434",  # no scheme/host
        "http://",  # no host
        "",  # empty
    ],
)
def test_ollama_base_url_requires_http_host(bad_url: str) -> None:
    with pytest.raises(ValueError, match="ollama_base_url must be an http"):
        _settings(ollama_base_url=bad_url)


def test_ollama_base_url_is_stripped() -> None:
    s = _settings(ollama_base_url="  http://localhost:11434  ")
    assert s.ollama_base_url == "http://localhost:11434"


def test_jwks_url_unparseable_ipv6_rejected() -> None:
    # urlsplit raises ValueError on an invalid IPv6 literal; the validator's
    # except branch must convert that into the https requirement error.
    with pytest.raises(ValueError, match="PALIMPSESTO_OIDC_JWKS_URL must use https"):
        _settings(oidc_jwks_url="http://[::1")


def test_dotenv_lookup_swallows_broken_dotenv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import dotenv

    from palimpsesto.config import _dotenv_lookup

    def _boom(_path: str) -> Any:
        raise RuntimeError("corrupt .env")

    monkeypatch.setattr(dotenv, "dotenv_values", _boom)
    assert _dotenv_lookup("PALIMPSESTO_SECRETS_DIR") is None


def test_dotenv_lookup_reads_value(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import dotenv

    from palimpsesto.config import _dotenv_lookup

    monkeypatch.setattr(
        dotenv,
        "dotenv_values",
        lambda _path: {"PALIMPSESTO_SECRETS_DIR": str(tmp_path)},
    )
    assert _dotenv_lookup("palimpsesto_secrets_dir") == str(tmp_path)
    monkeypatch.setattr(dotenv, "dotenv_values", lambda _path: {})
    assert _dotenv_lookup("PALIMPSESTO_SECRETS_DIR") is None


# ---------------------------------------------------------------------------
# data_lifecycle: export stream closing
# ---------------------------------------------------------------------------


class _Row:
    def __init__(self, mapping: dict[str, Any]) -> None:
        self._mapping = mapping


class _CloseableResult:
    """Async-iterator stream result WITH a close() coroutine."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)
        self.closed = False

    def __aiter__(self) -> Any:
        return self

    async def __anext__(self) -> Any:
        if not self._rows:
            raise StopAsyncIteration
        return self._rows.pop(0)

    async def close(self) -> None:
        self.closed = True


class _NoCloseResult:
    """Async-iterator stream result WITHOUT close (getattr -> None branch)."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def __aiter__(self) -> Any:
        return self

    async def __anext__(self) -> Any:
        if not self._rows:
            raise StopAsyncIteration
        return self._rows.pop(0)


class _ExportSession:
    def __init__(self, make_result: Any) -> None:
        self._make_result = make_result
        self.results: list[Any] = []

    async def stream(self, _statement: Any) -> Any:
        rows = [_Row({"id": 1, "tenant_id": "t"})] if not self.results else []
        result = self._make_result(rows)
        self.results.append(result)
        return result


async def test_export_closes_stream_results() -> None:
    session = _ExportSession(_CloseableResult)
    manifest = await export_tenant(session, "t", _StringIO())  # type: ignore[arg-type]
    assert manifest["rows"] == 1
    assert session.results and all(r.closed for r in session.results)


async def test_export_tolerates_stream_result_without_close() -> None:
    session = _ExportSession(_NoCloseResult)
    manifest = await export_tenant(session, "t", _StringIO())  # type: ignore[arg-type]
    assert manifest["rows"] == 1


class _StringIO:
    """Minimal TextIO stand-in collecting written lines."""

    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._chunks)


# ---------------------------------------------------------------------------
# data_lifecycle: document-tree deletion shapes
# ---------------------------------------------------------------------------


async def _seed_tree(session: Any) -> tuple[int, int, int]:
    """Doc1: version+2 chunks+contradiction. Doc2: version, no chunks. Doc3: bare."""
    doc1 = Document(title="Full", tenant_id="t1")
    doc2 = Document(title="NoChunks", tenant_id="t1")
    doc3 = Document(title="Bare", tenant_id="t1")
    session.add_all([doc1, doc2, doc3])
    await session.flush()

    ver1 = DocumentVersion(
        document_id=doc1.id,
        tenant_id="t1",
        version_no=1,
        content_hash="a" * 64,
        valid_from=date(2020, 1, 1),
    )
    ver2 = DocumentVersion(
        document_id=doc2.id,
        tenant_id="t1",
        version_no=1,
        content_hash="b" * 64,
        valid_from=date(2020, 1, 1),
    )
    session.add_all([ver1, ver2])
    await session.flush()

    chunk1 = Chunk(version_id=ver1.id, tenant_id="t1", position=1, text="x")
    chunk2 = Chunk(version_id=ver1.id, tenant_id="t1", position=2, text="y")
    session.add_all([chunk1, chunk2])
    await session.flush()

    session.add(
        Contradiction(
            chunk_a_id=chunk1.id,
            chunk_b_id=chunk2.id,
            tenant_id="t1",
            nli_score=0.9,
        )
    )
    await session.flush()
    return int(doc1.id), int(doc2.id), int(doc3.id)


async def test_delete_document_tree_all_shapes(session: Any) -> None:
    full_id, no_chunks_id, bare_id = await _seed_tree(session)

    async def _titles() -> list[str]:
        session.expire_all()
        return [d.title for d in (await session.execute(select(Document))).scalars().all()]

    async def _count(model: Any) -> int:
        session.expire_all()
        return int((await session.execute(select(func.count()).select_from(model))).scalar_one())

    # full tree: contradictions -> chunks -> versions -> document all gone
    await _delete_document_tree(session, "t1", full_id)
    await session.flush()
    assert await _titles() == ["NoChunks", "Bare"]
    assert await _count(Contradiction) == 0
    assert await _count(Chunk) == 0
    assert await _count(DocumentVersion) == 1  # doc2's version remains

    # version but no chunks: contradictions-delete is skipped, rest removed
    await _delete_document_tree(session, "t1", no_chunks_id)
    await session.flush()
    assert await _titles() == ["Bare"]
    assert await _count(DocumentVersion) == 0

    # no versions at all: only the document row is deleted
    await _delete_document_tree(session, "t1", bare_id)
    await session.flush()
    assert await _titles() == []

    # nonexistent id / wrong tenant: still a no-op success
    await _delete_document_tree(session, "other-tenant", 999_999)
    await session.flush()
    assert await _titles() == []


async def test_collect_raw_paths_empty_ids_short_circuit(session: Any) -> None:
    assert await _collect_raw_paths(session, "t1", []) == []
    assert await _collect_raw_paths(session, "t1", [999_999]) == []


# ---------------------------------------------------------------------------
# data_lifecycle: snapshot purge confinement + failure tolerance
# ---------------------------------------------------------------------------


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    (root / "snapshots").mkdir(parents=True)
    monkeypatch.setattr(settings, "data_dir", root)
    return root


def test_purge_outside_snapshots_tree_skipped(
    data_root: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me", encoding="utf-8")

    with caplog.at_level("WARNING", logger="palimpsesto.data_lifecycle"):
        _purge_snapshot_files_sync([str(outside)])

    assert outside.exists()  # confinement: never unlink outside the tree
    assert any("outside snapshots tree" in r.message for r in caplog.records)


def test_purge_inside_tree_deletes_file(data_root: Path) -> None:
    target = data_root / "snapshots" / "snap.txt"
    target.write_text("gone", encoding="utf-8")
    _purge_snapshot_files_sync([str(target)])
    assert not target.exists()


def test_purge_failure_is_swallowed(data_root: Path, caplog: pytest.LogCaptureFixture) -> None:
    # a directory inside the tree: unlink() raises IsADirectoryError, which
    # the best-effort purge must swallow (never break the caller's commit)
    directory = data_root / "snapshots" / "a-directory"
    directory.mkdir()

    with caplog.at_level("WARNING", logger="palimpsesto.data_lifecycle"):
        _purge_snapshot_files_sync([str(directory)])

    assert directory.exists()
    assert any("Failed to purge snapshot file" in r.message for r in caplog.records)


def test_purge_missing_file_is_fine(data_root: Path) -> None:
    _purge_snapshot_files_sync([str(data_root / "snapshots" / "nope.txt")])


def test_defer_purge_falls_back_to_immediate_for_test_doubles(data_root: Path) -> None:
    target = data_root / "snapshots" / "immediate.txt"
    target.write_text("x", encoding="utf-8")

    # no real ORM sync session -> immediate purge (no transaction semantics)
    _defer_snapshot_purge(SimpleNamespace(sync_session=None), [str(target)])  # type: ignore[arg-type]
    assert not target.exists()

    target.write_text("x", encoding="utf-8")
    _defer_snapshot_purge(SimpleNamespace(), [str(target)])  # type: ignore[arg-type]
    assert not target.exists()


def test_defer_purge_empty_paths_is_noop(data_root: Path) -> None:
    _defer_snapshot_purge(SimpleNamespace(sync_session=None), [])  # type: ignore[arg-type]


def test_defer_purge_outcome_none_leaves_queue_then_commit_purges(
    data_root: Path, tmp_path: Path
) -> None:
    """after_transaction_end with no recorded outcome: queue retained.

    Simulates the outermost transaction ending without a commit/rollback
    outcome recorded (dispatch fired directly); the subsequent real commit
    must still purge the retained queue.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session as SyncSession

    target = data_root / "snapshots" / "deferred.txt"
    target.write_text("x", encoding="utf-8")

    engine = create_engine(f"sqlite:///{tmp_path / 'defer.db'}")
    sync_session = SyncSession(engine)
    try:
        wrapper = SimpleNamespace(sync_session=sync_session)
        _defer_snapshot_purge(wrapper, [str(target)])  # type: ignore[arg-type]
        # second defer on the same session: queue extended, listeners not re-registered
        _defer_snapshot_purge(wrapper, [str(target)])  # type: ignore[arg-type]
        assert sync_session.info[_PENDING_PURGE_KEY] == [str(target), str(target)]

        # outermost tx end, no outcome recorded -> nothing purged/discarded
        sync_session.dispatch.after_transaction_end(  # type: ignore[attr-defined]
            sync_session, SimpleNamespace(nested=False)
        )
        assert target.exists()
        assert sync_session.info[_PENDING_PURGE_KEY] == [str(target), str(target)]

        # a real commit afterwards purges the retained queue
        sync_session.begin()
        sync_session.commit()
        assert not target.exists()
        assert sync_session.info[_PENDING_PURGE_KEY] == []

        # a second (empty-queue) commit also ends cleanly: commit outcome
        # recorded but no paths queued -> purge skipped, queue stays empty
        sync_session.begin()
        sync_session.commit()
        assert sync_session.info[_PENDING_PURGE_KEY] == []

        # rollback path: queue discarded, file kept
        target.write_text("x", encoding="utf-8")
        _defer_snapshot_purge(wrapper, [str(target)])  # type: ignore[arg-type]
        assert sync_session.info[_PENDING_PURGE_KEY] == [str(target)]
        sync_session.begin()
        sync_session.rollback()
        assert target.exists()
        assert sync_session.info[_PENDING_PURGE_KEY] == []
    finally:
        sync_session.close()
        engine.dispose()


def test_defer_purge_is_session_class_instance_check(data_root: Path) -> None:
    # a MagicMock sync_session is not a Session -> immediate fallback path
    from unittest.mock import MagicMock

    target = data_root / "snapshots" / "mocked.txt"
    target.write_text("x", encoding="utf-8")
    _defer_snapshot_purge(SimpleNamespace(sync_session=MagicMock()), [str(target)])  # type: ignore[arg-type]
    assert not target.exists()
    assert isinstance(Session, type)  # import sanity for the isinstance branch type


# ---------------------------------------------------------------------------
# data_lifecycle: retention window edges
# ---------------------------------------------------------------------------


async def test_retention_window_above_max_rejected(session: Any) -> None:
    with pytest.raises(ValueError, match="older_than_days must be <= 36500"):
        await retention_candidates(session, "t1", 36_501)
    with pytest.raises(ValueError, match="older_than_days must be >= 0"):
        await retention_candidates(session, "t1", -5)


async def test_retention_window_at_max_accepted(session: Any) -> None:
    # exactly 36500 days: accepted, queries, finds nothing on an empty DB
    assert await retention_candidates(session, "t1", 36_500) == []
    assert await retention_candidates(session, "t1", 0) == []


# ---------------------------------------------------------------------------
# sanity: metadata tables the lifecycle helpers rely on still line up
# ---------------------------------------------------------------------------


def test_tenant_tables_include_expected_names() -> None:
    tenant_tables = {
        name for name, table in Base.metadata.tables.items() if "tenant_id" in table.columns
    }
    assert {"documents", "document_versions", "chunks", "contradictions", "audit_log"} <= (
        tenant_tables
    )
    assert "eval_runs" in tenant_tables

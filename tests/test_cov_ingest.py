"""Coverage tests for ingest pipeline / snapshot / SharePoint sync error paths."""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from palimpsesto.config import settings
from palimpsesto.connectors.sharepoint import (
    UNPARSEABLE_TIMESTAMP,
    DeltaPage,
    DriveItem,
    InMemorySyncState,
    SharePointVersion,
)
from palimpsesto.db.models import Document, DocumentVersion, VersionStatus
from palimpsesto.ingest import pipeline as pipeline_mod
from palimpsesto.ingest.pipeline import (
    IngestionError,
    IngestionPipeline,
    VersionConflictError,
)
from palimpsesto.ingest.sharepoint_sync import sync_sharepoint
from palimpsesto.ingest.snapshot import Snapshot, SnapshotError

NOW_DT = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)


# --------------------------------------------------------------------- helpers


class _SavepointCM:
    """Stateless no-op savepoint context manager (reusable)."""

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _result(*, scalar: Any = None, scalars: Any = ()) -> MagicMock:
    result = MagicMock()
    result.scalar_one_or_none.return_value = scalar
    result.scalars.return_value.all.return_value = list(scalars)
    return result


def _session(
    *,
    execute: Any = None,
    flush_side_effect: Any = None,
) -> AsyncMock:
    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock(side_effect=flush_side_effect)
    session.begin_nested = MagicMock(return_value=_SavepointCM())
    if execute is not None:
        session.execute = AsyncMock(side_effect=execute) if isinstance(execute, list) else execute
    else:
        session.execute = AsyncMock(return_value=_result(scalars=[]))
    return session


def _pipeline(
    tmp_path: Path, session: AsyncMock | None = None
) -> tuple[IngestionPipeline, AsyncMock]:
    if session is None:
        session = _session()
    pipe = IngestionPipeline(session=session)
    pipe.snapshot = Snapshot(data_dir=tmp_path / "data")
    pipe._embedding_client = SimpleNamespace(  # type: ignore[attr-defined]
        embed=AsyncMock(return_value=[0.0] * settings.embedding_dim)
    )
    return pipe, session


def _source(
    tmp_path: Path, name: str = "doc.md", text: str = "# Title\n\nBody text here.\n"
) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _chunk(text: str = "Body text", section: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        section=section,
        position=0,
        page=None,
        text_source="native",
        ocr_confidence=None,
        ocr_engine=None,
    )


def _parsed(text: str = "Body text") -> SimpleNamespace:
    return SimpleNamespace(text=text, sections=[])


def _stub_doc(pipe: IngestionPipeline, *, existing: Any = None) -> Document:
    document = Document(id=7, title="Doc", tenant_id="tenant-a")
    pipe._get_or_create_document = AsyncMock(return_value=document)  # type: ignore[method-assign]
    pipe._find_version_by_hash = AsyncMock(return_value=existing)  # type: ignore[method-assign]
    return document


def _version(
    *,
    vid: int | None = 2,
    valid_from: date = date(2024, 6, 1),
    valid_to: date | None = None,
    known_to: datetime | None = None,
    status: VersionStatus = VersionStatus.VIGENTE,
) -> DocumentVersion:
    return DocumentVersion(
        id=vid,
        document_id=1,
        version_no=2,
        content_hash="h2",
        valid_from=valid_from,
        valid_to=valid_to,
        known_to=known_to,
        status=status,
    )


def _previous(
    *,
    vid: int | None = 1,
    valid_from: date = date(2024, 1, 1),
    valid_to: date | None = None,
    known_to: datetime | None = None,
    status: VersionStatus = VersionStatus.VIGENTE,
) -> DocumentVersion:
    return DocumentVersion(
        id=vid,
        document_id=1,
        version_no=1,
        content_hash="h1",
        valid_from=valid_from,
        valid_to=valid_to,
        known_to=known_to,
        status=status,
    )


# --------------------------------------------------------------- pipeline ingest


class TestIngestDocumentErrorPaths:
    @pytest.mark.asyncio
    async def test_title_too_long_async(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        with pytest.raises(IngestionError, match="exceeds 500"):
            await pipe.ingest_document(_source(tmp_path), "y" * 600, date(2024, 1, 1))

    @pytest.mark.asyncio
    async def test_initial_stat_missing_file(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        with pytest.raises(IngestionError, match="Failed to ingest document"):
            await pipe.ingest_document(tmp_path / "nope.md", "Doc", date(2024, 1, 1))

    @pytest.mark.asyncio
    async def test_source_changed_after_parse(self, tmp_path: Path, monkeypatch: Any) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path)

        def fake_parse(_path: Path) -> Any:
            _path.write_text(_path.read_text(encoding="utf-8") + "extra", encoding="utf-8")
            return _parsed()

        monkeypatch.setattr(pipeline_mod, "parse_document", fake_parse)
        with pytest.raises(IngestionError, match="source file changed during ingest"):
            await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)

    @pytest.mark.asyncio
    async def test_source_stat_fails_after_parse(self, tmp_path: Path, monkeypatch: Any) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path)

        def fake_parse(path: Path) -> Any:
            path.unlink()
            return _parsed()

        monkeypatch.setattr(pipeline_mod, "parse_document", fake_parse)
        with pytest.raises(IngestionError, match="Failed to ingest document"):
            await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)
        assert not src.exists()

    @pytest.mark.asyncio
    async def test_source_changed_after_hash(self, tmp_path: Path, monkeypatch: Any) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path)
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed())

        def fake_hash(_path: Path) -> str:
            src.write_text(src.read_text(encoding="utf-8") + "grown", encoding="utf-8")
            return "a" * 64

        monkeypatch.setattr(pipeline_mod, "compute_file_hash", fake_hash)
        with pytest.raises(IngestionError, match="source file changed during ingest"):
            await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)

    @pytest.mark.asyncio
    async def test_source_changed_after_chunk(self, tmp_path: Path, monkeypatch: Any) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path)
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed())
        monkeypatch.setattr(pipeline_mod, "compute_file_hash", lambda _p: "a" * 64)

        def fake_chunk(_parsed_doc: Any) -> list[Any]:
            src.write_text(src.read_text(encoding="utf-8") + "more", encoding="utf-8")
            return [_chunk()]

        monkeypatch.setattr(pipeline_mod, "chunk_document", fake_chunk)
        with pytest.raises(IngestionError, match="source file changed during ingest"):
            await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)

    @pytest.mark.asyncio
    async def test_no_chunks_rejected_before_snapshot(
        self, tmp_path: Path, monkeypatch: Any
    ) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path)
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed())
        monkeypatch.setattr(pipeline_mod, "compute_file_hash", lambda _p: "a" * 64)
        monkeypatch.setattr(pipeline_mod, "chunk_document", lambda _d: [])
        with pytest.raises(IngestionError, match="document produced no chunks"):
            await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)
        assert not list((tmp_path / "data").rglob("*.md"))

    @pytest.mark.asyncio
    async def test_source_changed_after_snapshot_discards_it(
        self, tmp_path: Path, monkeypatch: Any
    ) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path)
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed())
        monkeypatch.setattr(pipeline_mod, "compute_file_hash", lambda _p: "b" * 64)
        monkeypatch.setattr(pipeline_mod, "chunk_document", lambda _d: [_chunk()])
        real_create = pipe.snapshot.create_snapshot

        def wrapping_create(*args: Any, **kwargs: Any) -> Any:
            result = real_create(*args, **kwargs)  # type: ignore[arg-type]
            src.write_text(src.read_text(encoding="utf-8") + "raced", encoding="utf-8")
            return result

        pipe.snapshot.create_snapshot = wrapping_create  # type: ignore[method-assign]
        expected = pipe.snapshot.snapshot_path_for("tenant-a", 7, 1, "b" * 12 + "-doc.md")
        with pytest.raises(IngestionError, match="source file changed during ingest"):
            await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)
        assert not expected.exists()

    @pytest.mark.asyncio
    async def test_snapshot_hash_mismatch_discards(self, tmp_path: Path, monkeypatch: Any) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path)
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed())
        monkeypatch.setattr(pipeline_mod, "chunk_document", lambda _d: [_chunk()])
        hashes = iter(["c" * 64, "d" * 64])
        monkeypatch.setattr(pipeline_mod, "compute_file_hash", lambda _p: next(hashes))
        expected = pipe.snapshot.snapshot_path_for("tenant-a", 7, 1, "c" * 12 + "-doc.md")
        with pytest.raises(IngestionError, match="snapshot content changed during ingest"):
            await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)
        assert not expected.exists()

    @pytest.mark.asyncio
    async def test_snapshot_stat_failure_sig_none_then_success(
        self, tmp_path: Path, monkeypatch: Any
    ) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path)
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed())
        monkeypatch.setattr(pipeline_mod, "compute_file_hash", lambda _p: "a" * 64)
        monkeypatch.setattr(pipeline_mod, "chunk_document", lambda _d: [_chunk()])
        missing = tmp_path / "missing-snapshot.md"
        pipe.snapshot.create_snapshot = MagicMock(  # type: ignore[method-assign]
            return_value=("a" * 64, str(missing))
        )
        pipe._embed_chunks = AsyncMock(return_value=[[0.0] * settings.embedding_dim])  # type: ignore[method-assign]
        result = await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)
        assert result.content_hash == "a" * 64
        assert result.raw_path == str(missing)

    @pytest.mark.asyncio
    async def test_version_conflict_keeps_snapshot(self, tmp_path: Path, monkeypatch: Any) -> None:
        session = _session(flush_side_effect=IntegrityError("insert", {}, Exception("unique")))
        pipe, _ = _pipeline(tmp_path, session)
        _stub_doc(pipe)
        src = _source(tmp_path)
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed())
        monkeypatch.setattr(pipeline_mod, "compute_file_hash", lambda _p: "e" * 64)
        monkeypatch.setattr(pipeline_mod, "chunk_document", lambda _d: [_chunk()])
        expected = pipe.snapshot.snapshot_path_for("tenant-a", 7, 1, "e" * 12 + "-doc.md")
        with pytest.raises(VersionConflictError, match="concurrent version change"):
            await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)
        # Conflict deliberately orphans (does not delete) the snapshot.
        assert expected.exists()

    @pytest.mark.asyncio
    async def test_cancellation_discards_snapshot(self, tmp_path: Path, monkeypatch: Any) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path)
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed())
        monkeypatch.setattr(pipeline_mod, "compute_file_hash", lambda _p: "f" * 64)
        monkeypatch.setattr(pipeline_mod, "chunk_document", lambda _d: [_chunk()])
        pipe._close_previous_version = AsyncMock(  # type: ignore[method-assign]
            side_effect=asyncio.CancelledError()
        )
        expected = pipe.snapshot.snapshot_path_for("tenant-a", 7, 1, "f" * 12 + "-doc.md")
        with pytest.raises(asyncio.CancelledError):
            await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=1)
        assert not expected.exists()

    @pytest.mark.asyncio
    async def test_success_real_parse_chunk_snapshot(
        self, tmp_path: Path, monkeypatch: Any
    ) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        src = _source(tmp_path, text="# Heading\n\nSome real body text for chunking.\n")
        result = await pipe.ingest_document(src, "Doc", date(2024, 1, 1), version_no=3)
        assert result.version_no == 3
        assert result.raw_path is not None and Path(result.raw_path).exists()


class TestDiscardSnapshot:
    @pytest.mark.asyncio
    async def test_none_path_noop(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        await pipe._discard_snapshot(None, (1, 2, 3))

    @pytest.mark.asyncio
    async def test_sig_none_never_unlinks(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        target = tmp_path / "snap.md"
        target.write_text("keep", encoding="utf-8")
        await pipe._discard_snapshot(str(target), None)
        assert target.exists()

    @pytest.mark.asyncio
    async def test_missing_file_stat_failure_swallowed(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        await pipe._discard_snapshot(str(tmp_path / "gone.md"), (111, 222, 333))

    @pytest.mark.asyncio
    async def test_sig_mismatch_keeps_file(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        target = tmp_path / "snap.md"
        target.write_text("keep", encoding="utf-8")
        await pipe._discard_snapshot(str(target), (999999, 999999, 999999))
        assert target.exists()

    @pytest.mark.asyncio
    async def test_matching_sig_unlinks(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        target = tmp_path / "snap.md"
        target.write_text("drop", encoding="utf-8")
        st = target.stat()
        await pipe._discard_snapshot(str(target), (st.st_ino, st.st_mtime_ns, st.st_size))
        assert not target.exists()

    @pytest.mark.asyncio
    async def test_unlink_failure_warns_and_swallows(self, tmp_path: Path) -> None:
        # A directory with a matching sig: Path.unlink() raises IsADirectoryError,
        # exercising the cleanup-failure warning branch without masking anything.
        pipe, _ = _pipeline(tmp_path)
        target = tmp_path / "snapdir"
        target.mkdir()
        st = target.stat()
        await pipe._discard_snapshot(str(target), (st.st_ino, st.st_mtime_ns, st.st_size))
        assert target.is_dir()


class TestEmbedChunk:
    @pytest.mark.asyncio
    async def test_embed_exception_returns_none(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        pipe._embedding_client = SimpleNamespace(  # type: ignore[attr-defined]
            embed=AsyncMock(side_effect=RuntimeError("ollama down"))
        )
        assert await pipe._embed_chunk("hello") is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("empty", [[], None])
    async def test_embed_empty_returns_none(self, tmp_path: Path, empty: Any) -> None:
        pipe, _ = _pipeline(tmp_path)
        pipe._embedding_client = SimpleNamespace(  # type: ignore[attr-defined]
            embed=AsyncMock(return_value=empty)
        )
        assert await pipe._embed_chunk("hello") is None

    @pytest.mark.asyncio
    async def test_embed_dim_mismatch_returns_none(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        pipe._embedding_client = SimpleNamespace(  # type: ignore[attr-defined]
            embed=AsyncMock(return_value=[0.1, 0.2])
        )
        assert await pipe._embed_chunk("hello") is None

    @pytest.mark.asyncio
    async def test_embed_ok_with_monkeypatched_dim(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "embedding_dim", 3)
        pipe, _ = _pipeline(tmp_path)
        pipe._embedding_client = SimpleNamespace(  # type: ignore[attr-defined]
            embed=AsyncMock(return_value=[1.0, 2.0, 3.0])
        )
        assert await pipe._embed_chunk("hello") == [1.0, 2.0, 3.0]
        pipe._embedding_client = SimpleNamespace(  # type: ignore[attr-defined]
            embed=AsyncMock(return_value=[1.0, 2.0])
        )
        assert await pipe._embed_chunk("hello") is None

    @pytest.mark.asyncio
    async def test_embed_ok_default_dim(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        vec = await pipe._embed_chunk("hello")
        assert vec is not None and len(vec) == settings.embedding_dim


class TestLockDocumentForIngest:
    def _pipe_with_bind(self, dialect_name: str, info: dict[str, Any]) -> Any:
        session = SimpleNamespace(
            info=info,
            bind=SimpleNamespace(dialect=SimpleNamespace(name=dialect_name)),
            execute=AsyncMock(),
        )
        return IngestionPipeline(session), session  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_postgresql_executes_advisory_lock_with_tenant_key(self) -> None:
        pipe, session = self._pipe_with_bind("postgresql", {"tenant_id": "t1"})
        await pipe._lock_document_for_ingest("Regulamento")
        session.execute.assert_awaited_once()
        statement, params = session.execute.await_args.args
        assert "pg_advisory_xact_lock" in str(statement)
        assert params == {"key": "t1:Regulamento"}

    @pytest.mark.asyncio
    async def test_missing_tenant_falls_back_to_default(self) -> None:
        pipe, session = self._pipe_with_bind("postgresql", {})
        await pipe._lock_document_for_ingest("Regulamento")
        _statement, params = session.execute.await_args.args
        assert params == {"key": f"{settings.default_tenant}:Regulamento"}

    @pytest.mark.asyncio
    async def test_non_postgresql_skips_lock(self) -> None:
        pipe, session = self._pipe_with_bind("sqlite", {"tenant_id": "t1"})
        await pipe._lock_document_for_ingest("Regulamento")
        session.execute.assert_not_awaited()


class TestEmbedChunksBatch:
    @pytest.mark.asyncio
    async def test_empty_texts_short_circuits(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        assert await pipe._embed_chunks([]) == []

    @pytest.mark.asyncio
    async def test_batch_success_filters_wrong_dim_vectors(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        good = [0.1] * settings.embedding_dim
        pipe._embedding_client = SimpleNamespace(  # type: ignore[attr-defined]
            embed_batch=AsyncMock(return_value=[good, [], [0.2] * (settings.embedding_dim - 1)])
        )
        assert await pipe._embed_chunks(["a", "b", "c"]) == [good, None, None]

    @pytest.mark.asyncio
    async def test_batch_failure_falls_back_per_chunk(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        pipe._embedding_client = SimpleNamespace(  # type: ignore[attr-defined]
            embed_batch=AsyncMock(side_effect=RuntimeError("batch down"))
        )
        good = [0.3] * settings.embedding_dim
        pipe._embed_chunk = AsyncMock(side_effect=[good, None])  # type: ignore[method-assign]
        assert await pipe._embed_chunks(["a", "b"]) == [good, None]

    @pytest.mark.asyncio
    async def test_no_batch_method_falls_back_per_chunk(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        # _pipeline's fake client has only `embed` (no embed_batch attr).
        good = [0.4] * settings.embedding_dim
        pipe._embed_chunk = AsyncMock(return_value=good)  # type: ignore[method-assign]
        assert await pipe._embed_chunks(["a"]) == [good]

    @pytest.mark.asyncio
    async def test_batch_cancellation_propagates(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        pipe._embedding_client = SimpleNamespace(  # type: ignore[attr-defined]
            embed_batch=AsyncMock(side_effect=asyncio.CancelledError())
        )
        with pytest.raises(asyncio.CancelledError):
            await pipe._embed_chunks(["a"])


class TestBackfillEmbeddings:
    def _pipe_with_missing(self, tmp_path: Path, missing: list[Any]) -> tuple[Any, AsyncMock]:
        session = _session(execute=AsyncMock(return_value=_result(scalars=missing)))
        pipe, _ = _pipeline(tmp_path, session)
        return pipe, session

    @pytest.mark.asyncio
    async def test_no_missing_returns_early(self, tmp_path: Path) -> None:
        pipe, session = self._pipe_with_missing(tmp_path, [])
        pipe._embed_chunks = AsyncMock(return_value=[])  # type: ignore[method-assign]
        await pipe._backfill_embeddings(SimpleNamespace(id=42))  # type: ignore[arg-type]
        pipe._embed_chunks.assert_not_called()  # type: ignore[attr-defined]
        session.flush.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_fills_some_and_flushes(self, tmp_path: Path) -> None:
        c1 = SimpleNamespace(text="a", embedding=None)
        c2 = SimpleNamespace(text="b", embedding=None)
        c3 = SimpleNamespace(text="c", embedding=None)
        pipe, session = self._pipe_with_missing(tmp_path, [c1, c2, c3])
        pipe._embed_chunks = AsyncMock(return_value=[[1.0], None, [3.0]])  # type: ignore[method-assign]
        await pipe._backfill_embeddings(SimpleNamespace(id=42))  # type: ignore[arg-type]
        assert c1.embedding == [1.0]
        assert c2.embedding is None
        assert c3.embedding == [3.0]
        session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_all_none_embeddings_no_flush(self, tmp_path: Path) -> None:
        c1 = SimpleNamespace(text="a", embedding=None)
        c2 = SimpleNamespace(text="b", embedding=None)
        pipe, session = self._pipe_with_missing(tmp_path, [c1, c2])
        pipe._embed_chunks = AsyncMock(return_value=[None, None])  # type: ignore[method-assign]
        await pipe._backfill_embeddings(SimpleNamespace(id=42))  # type: ignore[arg-type]
        assert c1.embedding is None and c2.embedding is None
        session.flush.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_generic_failure_swallowed(self, tmp_path: Path) -> None:
        session = _session(execute=AsyncMock(side_effect=RuntimeError("db down")))
        pipe, _ = _pipeline(tmp_path, session)
        # Must not raise: backfill degrades to leaving NULLs.
        await pipe._backfill_embeddings(SimpleNamespace(id=42))  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_embed_failure_swallowed(self, tmp_path: Path) -> None:
        c1 = SimpleNamespace(text="a", embedding=None)
        pipe, session = self._pipe_with_missing(tmp_path, [c1])
        pipe._embed_chunks = AsyncMock(side_effect=RuntimeError("embed boom"))  # type: ignore[method-assign]
        await pipe._backfill_embeddings(SimpleNamespace(id=42))  # type: ignore[arg-type]
        assert c1.embedding is None
        session.flush.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_cancellation_propagates(self, tmp_path: Path) -> None:
        session = _session(execute=AsyncMock(side_effect=asyncio.CancelledError()))
        pipe, _ = _pipeline(tmp_path, session)
        with pytest.raises(asyncio.CancelledError):
            await pipe._backfill_embeddings(SimpleNamespace(id=42))  # type: ignore[arg-type]


class TestRemoveBySourceUri:
    @pytest.mark.asyncio
    async def test_no_document_returns_false(self, tmp_path: Path) -> None:
        session = _session(execute=AsyncMock(return_value=_result(scalars=[])))
        pipe, _ = _pipeline(tmp_path, session)
        assert await pipe.remove_document_by_source_uri("sharepoint://missing") is False
        assert session.execute.await_count == 1

    @pytest.mark.asyncio
    async def test_deletes_each_match(self, tmp_path: Path) -> None:
        docs = [SimpleNamespace(id=3), SimpleNamespace(id=4)]
        session = _session(
            execute=AsyncMock(side_effect=[_result(scalars=docs), _result(), _result()])
        )
        pipe, _ = _pipeline(tmp_path, session)
        assert await pipe.remove_document_by_source_uri("sharepoint://i1") is True
        # 1 select + 2 deletes
        assert session.execute.await_count == 3


class TestGetOrCreateDocument:
    @pytest.mark.asyncio
    async def test_uri_match_same_title_no_rename_lookup(self, tmp_path: Path) -> None:
        doc = Document(id=1, title="New Title", tenant_id="t", source_uri="sp://i1")
        session = _session(execute=AsyncMock(side_effect=[_result(scalars=[doc])]))
        pipe, _ = _pipeline(tmp_path, session)
        result = await pipe._get_or_create_document("New Title", "sp://i1")
        assert result is doc
        assert session.execute.await_count == 1

    @pytest.mark.asyncio
    async def test_uri_match_renames_when_title_free(self, tmp_path: Path) -> None:
        doc = Document(id=1, title="Old Title", tenant_id="t", source_uri="sp://i1")
        session = _session(
            execute=AsyncMock(side_effect=[_result(scalars=[doc]), _result(scalar=None)])
        )
        pipe, _ = _pipeline(tmp_path, session)
        result = await pipe._get_or_create_document("New Title", "sp://i1")
        assert result is doc
        assert doc.title == "New Title"

    @pytest.mark.asyncio
    async def test_uri_match_rename_conflict_reverts(self, tmp_path: Path) -> None:
        doc = Document(id=1, title="Old Title", tenant_id="t", source_uri="sp://i1")
        session = _session(
            execute=AsyncMock(side_effect=[_result(scalars=[doc]), _result(scalar=None)]),
            flush_side_effect=IntegrityError("rename", {}, Exception("unique")),
        )
        pipe, _ = _pipeline(tmp_path, session)
        result = await pipe._get_or_create_document("New Title", "sp://i1")
        assert result is doc
        assert doc.title == "Old Title"

    @pytest.mark.asyncio
    async def test_uri_match_title_owned_elsewhere_keeps_old(self, tmp_path: Path) -> None:
        doc = Document(id=1, title="Old Title", tenant_id="t", source_uri="sp://i1")
        owner = Document(id=2, title="New Title", tenant_id="t")
        session = _session(
            execute=AsyncMock(side_effect=[_result(scalars=[doc]), _result(scalar=owner)])
        )
        pipe, _ = _pipeline(tmp_path, session)
        result = await pipe._get_or_create_document("New Title", "sp://i1")
        assert result is doc
        assert doc.title == "Old Title"

    @pytest.mark.asyncio
    async def test_uri_no_match_falls_back_to_title_existing(self, tmp_path: Path) -> None:
        existing = Document(id=5, title="Title", tenant_id="t")
        session = _session(
            execute=AsyncMock(side_effect=[_result(scalars=[]), _result(scalar=existing)])
        )
        pipe, _ = _pipeline(tmp_path, session)
        assert await pipe._get_or_create_document("Title", "sp://new") is existing

    @pytest.mark.asyncio
    async def test_uri_multiple_matches_falls_back_to_title(self, tmp_path: Path) -> None:
        d1 = Document(id=1, title="A", tenant_id="t", source_uri="sp://i1")
        d2 = Document(id=2, title="B", tenant_id="t", source_uri="sp://i1")
        by_title = Document(id=9, title="Title", tenant_id="t")
        session = _session(
            execute=AsyncMock(side_effect=[_result(scalars=[d1, d2]), _result(scalar=by_title)])
        )
        pipe, _ = _pipeline(tmp_path, session)
        assert await pipe._get_or_create_document("Title", "sp://i1") is by_title

    @pytest.mark.asyncio
    async def test_create_race_winner_reselected(self, tmp_path: Path) -> None:
        winner = Document(id=3, title="Title", tenant_id="t")
        session = _session(
            execute=AsyncMock(
                side_effect=[_result(scalars=[]), _result(scalar=None), _result(scalar=winner)]
            ),
            flush_side_effect=IntegrityError("insert", {}, Exception("unique")),
        )
        pipe, _ = _pipeline(tmp_path, session)
        assert await pipe._get_or_create_document("Title", "sp://i1") is winner

    @pytest.mark.asyncio
    async def test_create_race_no_winner_reraises(self, tmp_path: Path) -> None:
        session = _session(
            execute=AsyncMock(side_effect=[_result(scalar=None), _result(scalar=None)]),
            flush_side_effect=IntegrityError("insert", {}, Exception("unique")),
        )
        pipe, _ = _pipeline(tmp_path, session)
        with pytest.raises(IntegrityError):
            await pipe._get_or_create_document("Title", None)


class TestClosePreviousVersion:
    def _pipe_prev(self, tmp_path: Path, prevs: list[Any]) -> tuple[Any, AsyncMock]:
        session = _session(execute=AsyncMock(return_value=_result(scalars=prevs)))
        pipe, _ = _pipeline(tmp_path, session)
        return pipe, session

    @pytest.mark.asyncio
    async def test_future_caps_open_no_valid_to(self, tmp_path: Path) -> None:
        prev = _previous()
        pipe, session = self._pipe_prev(tmp_path, [prev])
        new = _version(valid_from=date(2030, 1, 1))
        await pipe._close_previous_version(new)
        assert prev.valid_to == date(2030, 1, 1)
        assert prev.known_to is None
        assert prev.status == VersionStatus.VIGENTE
        assert new.supersedes_id == 1
        session.flush.assert_awaited()

    @pytest.mark.asyncio
    async def test_future_caps_preset_valid_to(self, tmp_path: Path) -> None:
        prev = _previous(valid_to=date(2035, 1, 1))
        pipe, _ = self._pipe_prev(tmp_path, [prev])
        new = _version(valid_from=date(2030, 1, 1))
        await pipe._close_previous_version(new)
        assert prev.valid_to == date(2030, 1, 1)
        assert prev.known_to is None and prev.status == VersionStatus.VIGENTE
        assert new.supersedes_id == 1

    @pytest.mark.asyncio
    async def test_preset_not_beyond_no_cap_no_close_when_future(self, tmp_path: Path) -> None:
        prev = _previous(valid_to=date(2025, 1, 1))
        pipe, session = self._pipe_prev(tmp_path, [prev])
        new = _version(valid_from=date(2030, 1, 1))
        await pipe._close_previous_version(new)
        assert prev.valid_to == date(2025, 1, 1)
        assert prev.known_to is None and prev.status == VersionStatus.VIGENTE
        assert new.supersedes_id is None
        session.flush.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_effective_closes_and_caps_no_preset(self, tmp_path: Path) -> None:
        prev = _previous()
        pipe, _ = self._pipe_prev(tmp_path, [prev])
        new = _version()
        await pipe._close_previous_version(new)
        assert prev.known_to is not None
        assert prev.valid_to == date(2024, 6, 1)
        assert prev.status == VersionStatus.SUBSTITUIDA
        assert new.supersedes_id == 1

    @pytest.mark.asyncio
    async def test_effective_preset_beyond_capped_and_closed(self, tmp_path: Path) -> None:
        prev = _previous(valid_to=date(2035, 1, 1))
        pipe, _ = self._pipe_prev(tmp_path, [prev])
        await pipe._close_previous_version(_version())
        assert prev.valid_to == date(2024, 6, 1)
        assert prev.known_to is not None
        assert prev.status == VersionStatus.SUBSTITUIDA

    @pytest.mark.asyncio
    async def test_effective_preset_not_beyond_kept_but_closed(self, tmp_path: Path) -> None:
        prev = _previous(valid_to=date(2024, 3, 1))
        pipe, _ = self._pipe_prev(tmp_path, [prev])
        new = _version()
        await pipe._close_previous_version(new)
        assert prev.valid_to == date(2024, 3, 1)
        assert prev.known_to is not None
        assert prev.status == VersionStatus.SUBSTITUIDA
        assert new.supersedes_id == 1

    @pytest.mark.asyncio
    async def test_equal_dated_no_preset_closes_without_cap(self, tmp_path: Path) -> None:
        prev = _previous(valid_from=date(2024, 6, 1), valid_to=None)
        pipe, _ = self._pipe_prev(tmp_path, [prev])
        new = _version(valid_from=date(2024, 6, 1))
        await pipe._close_previous_version(new)
        assert prev.valid_to is None
        assert prev.known_to is not None
        assert prev.status == VersionStatus.SUBSTITUIDA
        assert new.supersedes_id == 1

    @pytest.mark.asyncio
    async def test_future_equal_dated_closes_belief_preset_kept(self, tmp_path: Path) -> None:
        prev = _previous(valid_from=date(2030, 1, 1), valid_to=date(2035, 1, 1))
        pipe, _ = self._pipe_prev(tmp_path, [prev])
        new = _version(valid_from=date(2030, 1, 1))
        await pipe._close_previous_version(new)
        # Equal date: belief closes even though successor is future-dated.
        assert prev.known_to is not None
        assert prev.status == VersionStatus.SUBSTITUIDA
        assert prev.valid_to == date(2035, 1, 1)
        assert new.supersedes_id == 1

    @pytest.mark.asyncio
    async def test_already_closed_preset_untouched_no_flush(self, tmp_path: Path) -> None:
        prev = _previous(
            valid_to=date(2035, 1, 1),
            known_to=datetime(2024, 3, 1, tzinfo=UTC),
            status=VersionStatus.SUBSTITUIDA,
        )
        pipe, session = self._pipe_prev(tmp_path, [prev])
        new = _version()
        await pipe._close_previous_version(new)
        assert prev.valid_to == date(2035, 1, 1)
        assert new.supersedes_id is None
        session.flush.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_already_closed_no_preset_capped_and_supersedes(self, tmp_path: Path) -> None:
        prev = _previous(known_to=datetime(2024, 3, 1, tzinfo=UTC), status=VersionStatus.VIGENTE)
        pipe, _ = self._pipe_prev(tmp_path, [prev])
        new = _version()
        await pipe._close_previous_version(new)
        assert prev.valid_to == date(2024, 6, 1)
        # Belief was already closed: status is not re-stamped.
        assert prev.status == VersionStatus.VIGENTE
        assert new.supersedes_id == 1

    @pytest.mark.asyncio
    async def test_previous_without_id_no_supersedes(self, tmp_path: Path) -> None:
        prev = _previous(vid=None)
        pipe, _ = self._pipe_prev(tmp_path, [prev])
        new = _version()
        await pipe._close_previous_version(new)
        assert prev.known_to is not None
        assert new.supersedes_id is None

    @pytest.mark.asyncio
    async def test_multiple_predecessors_first_supersedes_wins(self, tmp_path: Path) -> None:
        inert = _previous(
            vid=1,
            valid_to=date(2024, 2, 1),
            known_to=datetime(2024, 3, 1, tzinfo=UTC),
            status=VersionStatus.SUBSTITUIDA,
        )
        second = _previous(vid=2, valid_from=date(2024, 2, 1))
        third = _previous(vid=3, valid_from=date(2024, 3, 1))
        pipe, _ = self._pipe_prev(tmp_path, [inert, second, third])
        new = _version()
        await pipe._close_previous_version(new)
        assert new.supersedes_id == 2
        assert second.known_to is not None and third.known_to is not None
        assert inert.valid_to == date(2024, 2, 1)

    @pytest.mark.asyncio
    async def test_select_failure_swallowed(self, tmp_path: Path) -> None:
        prev = _previous()
        session = _session(execute=AsyncMock(side_effect=RuntimeError("select boom")))
        pipe, _ = _pipeline(tmp_path, session)
        new = _version()
        await pipe._close_previous_version(new)  # must not raise
        assert prev.known_to is None
        assert new.supersedes_id is None
        session.flush.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_no_predecessors_no_flush(self, tmp_path: Path) -> None:
        pipe, session = self._pipe_prev(tmp_path, [])
        await pipe._close_previous_version(_version())
        session.flush.assert_not_awaited()


class TestUpdateVersionStatus:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("valid_from", "valid_to", "expected"),
        [
            (date(2999, 1, 1), None, VersionStatus.AGENDADA),
            (date(2024, 1, 1), date(2024, 6, 1), VersionStatus.SUBSTITUIDA),
        ],
    )
    async def test_status_matrix_past(
        self, tmp_path: Path, valid_from: date, valid_to: date | None, expected: Any
    ) -> None:
        pipe, _ = _pipeline(tmp_path)
        pipe._close_previous_version = AsyncMock()  # type: ignore[method-assign]
        version = _version(valid_from=valid_from, valid_to=valid_to)
        await pipe._update_version_status(version)
        assert version.status == expected
        pipe._close_previous_version.assert_awaited_once()  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_future_wins_over_expired_valid_to(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        pipe._close_previous_version = AsyncMock()  # type: ignore[method-assign]
        future = date.today() + timedelta(days=30)
        version = _version(valid_from=future, valid_to=date.today())
        await pipe._update_version_status(version)
        assert version.status == VersionStatus.AGENDADA

    @pytest.mark.asyncio
    async def test_valid_to_today_is_substituida(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        pipe._close_previous_version = AsyncMock()  # type: ignore[method-assign]
        version = _version(valid_from=date(2024, 1, 1), valid_to=date.today())
        await pipe._update_version_status(version)
        assert version.status == VersionStatus.SUBSTITUIDA

    @pytest.mark.asyncio
    async def test_current_vigente(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        pipe._close_previous_version = AsyncMock()  # type: ignore[method-assign]
        version = _version(valid_from=date.today(), valid_to=None)
        await pipe._update_version_status(version)
        assert version.status == VersionStatus.VIGENTE


class TestIngestFolder:
    @pytest.mark.asyncio
    async def test_empty_folder_returns_empty(self, tmp_path: Path) -> None:
        folder = tmp_path / "empty"
        folder.mkdir()
        (folder / "notes.xyz").write_text("nope", encoding="utf-8")
        (folder / "sub").mkdir()
        pipe, _ = _pipeline(tmp_path)
        pipe.ingest_document = AsyncMock(return_value=MagicMock())  # type: ignore[method-assign]
        assert await pipe.ingest_folder(folder, "Doc", date(2024, 1, 1)) == []
        pipe.ingest_document.assert_not_awaited()  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_all_ok_recursive_supported_only(self, tmp_path: Path) -> None:
        folder = tmp_path / "docs"
        (folder / "sub").mkdir(parents=True)
        (folder / "a.md").write_text("# A\n\nbody\n", encoding="utf-8")
        (folder / "sub" / "b.TXT").write_text("body b\n", encoding="utf-8")
        (folder / "c.png").write_bytes(b"png")
        pipe, _ = _pipeline(tmp_path)
        sentinels = [MagicMock(name="v-a"), MagicMock(name="v-b")]
        pipe.ingest_document = AsyncMock(side_effect=sentinels)  # type: ignore[method-assign]
        result = await pipe.ingest_folder(folder, "Doc", date(2024, 1, 1))
        assert result == sentinels

    @pytest.mark.asyncio
    async def test_all_fail_aggregates(self, tmp_path: Path) -> None:
        folder = tmp_path / "docs"
        folder.mkdir()
        (folder / "a.md").write_text("# A\n\nbody\n", encoding="utf-8")
        (folder / "b.md").write_text("# B\n\nbody\n", encoding="utf-8")
        pipe, _ = _pipeline(tmp_path)
        pipe.ingest_document = AsyncMock(  # type: ignore[method-assign]
            side_effect=[IngestionError("boom-a"), IngestionError("boom-b")]
        )
        with pytest.raises(IngestionError, match=r"2 of 2 file\(s\) failed \(0 succeeded\)"):
            await pipe.ingest_folder(folder, "Doc", date(2024, 1, 1))
        assert pipe.ingest_document.await_count == 2  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_mixed_fail_reports_success_count(self, tmp_path: Path) -> None:
        folder = tmp_path / "docs"
        folder.mkdir()
        for name in ("a.md", "b.md", "c.md"):
            (folder / name).write_text("# X\n\nbody\n", encoding="utf-8")
        pipe, _ = _pipeline(tmp_path)
        pipe.ingest_document = AsyncMock(  # type: ignore[method-assign]
            side_effect=[MagicMock(), IngestionError("boom-b"), MagicMock()]
        )
        with pytest.raises(IngestionError, match=r"1 of 3 file\(s\) failed \(2 succeeded\)"):
            await pipe.ingest_folder(folder, "Doc", date(2024, 1, 1))


# --------------------------------------------------------------------- snapshot


class TestSnapshotCov:
    def test_safe_filename_budget_under_one(self) -> None:
        # Suffix alone exceeds the 255-byte budget -> byte-wise trim path.
        long_suffix = "a." + "x" * 300
        result = Snapshot._safe_filename(long_suffix)
        assert len(result.encode("utf-8")) == 255
        assert result.startswith("a.")

        # Suffix exactly 255 bytes -> budget 0 (< 1) also takes trim path.
        exact = "a." + "y" * 254
        assert len(Snapshot._safe_filename(exact).encode("utf-8")) == 255

    def test_safe_filename_regular_truncation_keeps_suffix(self) -> None:
        result = Snapshot._safe_filename("x" * 300 + ".md")
        assert len(result.encode("utf-8")) == 255
        assert result.endswith(".md")

    def test_tenant_segment_hash_fallbacks(self) -> None:
        def hashed(raw: str) -> str:
            return "t-" + hashlib.sha256(raw.encode()).hexdigest()[:16]

        assert Snapshot._tenant_segment(None) == hashed("")
        assert Snapshot._tenant_segment("") == hashed("")  # type: ignore[arg-type]
        assert Snapshot._tenant_segment(123) == hashed("123")  # type: ignore[arg-type]
        assert Snapshot._tenant_segment(".") == hashed(".")
        assert Snapshot._tenant_segment("..") == hashed("..")
        assert Snapshot._tenant_segment("has space") == hashed("has space")
        assert Snapshot._tenant_segment("uni-é") == hashed("uni-é")
        assert Snapshot._tenant_segment("../evil") == hashed("../evil")
        long_safe = "a" * 65
        assert Snapshot._tenant_segment(long_safe) == hashed(long_safe)
        assert Snapshot._tenant_segment("ok-tenant_1.2") == "ok-tenant_1.2"
        assert Snapshot._tenant_segment("a" * 64) == "a" * 64

    def test_get_path_only_meta_or_subdir_returns_none(self, tmp_path: Path) -> None:
        snap = Snapshot(data_dir=tmp_path / "data")
        version_dir = snap.snapshot_path_for("tenant-a", 1, 1, "x.md").parent
        version_dir.mkdir(parents=True)
        (version_dir / "meta.txt").write_text("hash: abc\n", encoding="utf-8")
        (version_dir / "subdir").mkdir()
        assert snap.get_snapshot_path(1, 1, tenant_id="tenant-a") is None
        # Empty version dir likewise.
        empty_dir = snap.snapshot_path_for("tenant-a", 1, 2, "x.md").parent
        empty_dir.mkdir(parents=True)
        assert snap.get_snapshot_path(1, 2, tenant_id="tenant-a") is None

    def test_list_snapshots_stray_and_meta_edges(self, tmp_path: Path) -> None:
        snap = Snapshot(data_dir=tmp_path / "data")
        doc_dir = snap.snapshots_dir / "tenant-a" / "5"
        doc_dir.mkdir(parents=True)
        (doc_dir / "v99").write_text("file not dir", encoding="utf-8")
        (doc_dir / "other").mkdir()
        (doc_dir / "vendor").mkdir()
        (doc_dir / "v3").mkdir()  # no meta.txt
        v2 = doc_dir / "v2"
        v2.mkdir()
        (v2 / "meta.txt").write_text(
            "source: /x/y.md\nhash: abc123\nhash: second-ignored\n", encoding="utf-8"
        )
        v1 = doc_dir / "v1"
        v1.mkdir()
        (v1 / "meta.txt").write_text("source: /y\nno hash here\n", encoding="utf-8")
        v10 = doc_dir / "v10"
        v10.mkdir()
        (v10 / "meta.txt").write_text("hash:   spaced   \n", encoding="utf-8")
        assert snap.list_snapshots(5, tenant_id="tenant-a") == [(2, "abc123"), (10, "spaced")]

    def test_escape_via_symlinked_tenant_segment(self, tmp_path: Path) -> None:
        snap = Snapshot(data_dir=tmp_path / "data")
        snap.snapshots_dir.mkdir(parents=True)
        outside = tmp_path / "outside"
        (outside / "1" / "v1").mkdir(parents=True)
        keepsake = outside / "1" / "v1" / "keep.md"
        keepsake.write_text("keep", encoding="utf-8")
        (snap.snapshots_dir / "evil").symlink_to(outside, target_is_directory=True)

        with pytest.raises(SnapshotError, match="escapes snapshots tree"):
            snap.snapshot_path_for("evil", 1, 1, "f.md")
        with pytest.raises(SnapshotError, match="escapes snapshots tree"):
            snap.get_snapshot_path(1, 1, tenant_id="evil")
        with pytest.raises(SnapshotError, match="escapes snapshots tree"):
            snap.delete_snapshot(1, 1, tenant_id="evil")
        with pytest.raises(SnapshotError, match="escapes snapshots tree"):
            snap.list_snapshots(1, tenant_id="evil")
        assert keepsake.exists()

    @pytest.mark.parametrize(
        ("doc_id", "version_no"),
        [(-1, 1), (1, -1), (True, 1), (1, False)],
    )
    def test_invalid_component_ids(self, tmp_path: Path, doc_id: Any, version_no: Any) -> None:
        snap = Snapshot(data_dir=tmp_path / "data")
        with pytest.raises(SnapshotError):
            snap.snapshot_path_for("t", doc_id, version_no, "f.md")
        with pytest.raises(SnapshotError):
            snap.get_snapshot_path(doc_id, version_no)
        with pytest.raises(SnapshotError):
            snap.delete_snapshot(doc_id, version_no)

    def test_invalid_ids_string_and_float(self, tmp_path: Path) -> None:
        snap = Snapshot(data_dir=tmp_path / "data")
        with pytest.raises(SnapshotError):
            snap.snapshot_path_for("t", "../evil", 1, "f.md")  # type: ignore[arg-type]
        with pytest.raises(SnapshotError):
            snap.list_snapshots(1.5)  # type: ignore[arg-type]
        with pytest.raises(SnapshotError):
            snap.list_snapshots(-2)

    def test_create_snapshot_long_source_name_truncated_inside(self, tmp_path: Path) -> None:
        snap = Snapshot(data_dir=tmp_path / "data")
        # 254-byte source name is legal; the hash prefix pushes it past 255.
        src = tmp_path / ("s" * 251 + ".md")
        src.write_text("body", encoding="utf-8")
        _hash, path_str = snap.create_snapshot(src, document_id=1, version_no=1)
        path = Path(path_str)
        assert path.exists()
        assert len(path.name.encode("utf-8")) <= 255
        assert path.name.endswith(".md")


# ------------------------------------------------------------------ sharepoint


def _item(item_id: str = "i1", name: str = "doc.md", **kw: Any) -> DriveItem:
    return DriveItem(
        item_id=item_id,
        name=name,
        path=f"root/{name}",
        e_tag=kw.pop("e_tag", "etag-1"),
        content_hash="hash-1",
        last_modified=NOW_DT,
        **kw,
    )


def _sversion(version_id: str = "v1", when: datetime = NOW_DT) -> SharePointVersion:
    return SharePointVersion(version_id=version_id, last_modified=when, e_tag=f"e-{version_id}")


class _FakeSource:
    def __init__(
        self,
        items: list[DriveItem],
        versions: list[SharePointVersion] | None = None,
        tenant_id: str = "tenant-a",
    ) -> None:
        self.page = DeltaPage(items=items, delta_token="tok-1")
        self.tenant_id = tenant_id
        self.drive_id = "d1"
        self.committed = 0
        self.versions_calls: list[str] = []
        self._versions = versions if versions is not None else [_sversion()]

    async def delta(self, state: InMemorySyncState, *, commit: bool = True) -> DeltaPage:
        assert commit is False
        return self.page

    async def versions(self, item_id: str) -> list[SharePointVersion]:
        self.versions_calls.append(item_id)
        return list(self._versions)

    async def commit(self, state: InMemorySyncState, page: DeltaPage) -> None:
        self.committed += 1
        if page.delta_token:
            await state.set_token(self.tenant_id, self.drive_id, page.delta_token)


class _FakePipeline:
    """Records ingests; optional error is an exception instance or a raising callable."""

    def __init__(self, *, error: Any = None) -> None:
        self.calls: list[tuple[str, str, str, str | None]] = []
        self.temp_paths: list[Path] = []
        self._error = error

    async def ingest_document(
        self, file_path: Path, title: str, valid_from: Any, source_uri: str | None = None, **kw: Any
    ) -> object:
        self.temp_paths.append(Path(file_path))
        self.calls.append(
            (Path(file_path).read_text(encoding="utf-8"), title, str(valid_from), source_uri)
        )
        if self._error is not None:
            if callable(self._error):
                outcome = self._error()
                if callable(outcome):
                    outcome()
                elif isinstance(outcome, BaseException):
                    raise outcome
            else:
                raise self._error
        return object()


class _FakePipelineWithRemove(_FakePipeline):
    def __init__(self, *, error: Any = None) -> None:
        super().__init__(error=error)
        self.removed: list[str] = []

    async def remove_document_by_source_uri(self, source_uri: str) -> bool:
        self.removed.append(source_uri)
        return True


class _Fetcher:
    def __init__(self, content: Any = b"conteudo") -> None:
        self.content = content
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, item: DriveItem, version: SharePointVersion) -> Any:
        self.calls.append((item.item_id, version.version_id))
        return self.content


class TestSharepointSyncCov:
    @pytest.mark.asyncio
    async def test_tombstone_dry_run_does_not_remove(self) -> None:
        state = InMemorySyncState()
        await state.set_item_key("tenant-a", "d1", "i1", "etag-1")
        source = _FakeSource([_item(deleted=True)])
        pipeline = _FakePipelineWithRemove()
        fetch = _Fetcher()
        report = await sync_sharepoint(source, state, pipeline, fetch, dry_run=True)
        assert report.deleted == 1 and report.dry_run is True
        assert pipeline.removed == []
        assert await state.get_item_key("tenant-a", "d1", "i1") == "etag-1"
        assert source.committed == 0 and fetch.calls == []

    @pytest.mark.asyncio
    async def test_tombstone_with_remove_method(self) -> None:
        state = InMemorySyncState()
        await state.set_item_key("tenant-a", "d1", "i1", "etag-1")
        source = _FakeSource([_item(deleted=True)])
        pipeline = _FakePipelineWithRemove()
        report = await sync_sharepoint(source, state, pipeline, _Fetcher())
        assert report.deleted == 1
        assert pipeline.removed == ["sharepoint://i1"]
        assert await state.get_item_key("tenant-a", "d1", "i1") is None
        assert source.committed == 1

    @pytest.mark.asyncio
    async def test_tombstone_without_remove_method(self) -> None:
        state = InMemorySyncState()
        await state.set_item_key("tenant-a", "d1", "i1", "etag-1")
        source = _FakeSource([_item(deleted=True)])
        pipeline = _FakePipeline()  # no remove_document_by_source_uri attribute
        assert not hasattr(pipeline, "remove_document_by_source_uri")
        report = await sync_sharepoint(source, state, pipeline, _Fetcher())
        assert report.deleted == 1
        assert await state.get_item_key("tenant-a", "d1", "i1") is None
        assert source.committed == 1

    @pytest.mark.asyncio
    async def test_folder_skip_dry_run_no_key_no_versions(self) -> None:
        state = InMemorySyncState()
        source = _FakeSource([_item(name="folder", is_folder=True)])
        fetch = _Fetcher()
        report = await sync_sharepoint(source, state, _FakePipeline(), fetch, dry_run=True)
        assert report.skipped == 1 and report.items == 1 and report.versions == 0
        assert source.versions_calls == [] and fetch.calls == []
        assert await state.get_item_key("tenant-a", "d1", "i1") is None
        assert source.committed == 0

    @pytest.mark.asyncio
    async def test_unsupported_skip_non_dry_records_key(self) -> None:
        state = InMemorySyncState()
        source = _FakeSource([_item(name="sheet.xlsx")])
        fetch = _Fetcher()
        report = await sync_sharepoint(source, state, _FakePipeline(), fetch)
        assert report.skipped == 1 and report.ingested == 0
        assert source.versions_calls == [] and fetch.calls == []
        assert await state.get_item_key("tenant-a", "d1", "i1") == "etag-1"
        assert source.committed == 1

    @pytest.mark.asyncio
    async def test_unsupported_skip_dry_run_no_key(self) -> None:
        state = InMemorySyncState()
        source = _FakeSource([_item(name="archive.zip")])
        report = await sync_sharepoint(source, state, _FakePipeline(), _Fetcher(), dry_run=True)
        assert report.skipped == 1
        assert await state.get_item_key("tenant-a", "d1", "i1") is None
        assert source.committed == 0

    @pytest.mark.asyncio
    async def test_sentinel_version_dead_lettered_others_ingested(self) -> None:
        state = InMemorySyncState()
        versions = [_sversion("v2"), _sversion("v-sentinel", UNPARSEABLE_TIMESTAMP)]
        source = _FakeSource([_item()], versions=versions)
        fetch = _Fetcher()
        pipeline = _FakePipeline()
        report = await sync_sharepoint(source, state, pipeline, fetch)
        assert report.versions == 2 and report.failed == 1 and report.ingested == 1
        assert fetch.calls == [("i1", "v2")]
        assert len(pipeline.calls) == 1
        assert await state.get_item_key("tenant-a", "d1", "i1") == "etag-1"
        assert source.committed == 1

    @pytest.mark.asyncio
    async def test_sentinel_only_all_failed_but_committed(self) -> None:
        state = InMemorySyncState()
        source = _FakeSource([_item()], versions=[_sversion("v0", UNPARSEABLE_TIMESTAMP)])
        fetch = _Fetcher()
        report = await sync_sharepoint(source, state, _FakePipeline(), fetch)
        assert report.failed == 1 and report.ingested == 0
        assert fetch.calls == []
        assert source.committed == 1

    @pytest.mark.asyncio
    async def test_versions_ingested_oldest_first(self) -> None:
        state = InMemorySyncState()
        newer = _sversion("v-new", datetime(2024, 5, 1, tzinfo=UTC))
        older = _sversion("v-old", datetime(2024, 1, 1, tzinfo=UTC))
        source = _FakeSource([_item()], versions=[newer, older])  # Graph order: newest first
        pipeline = _FakePipeline()
        report = await sync_sharepoint(source, state, pipeline, _Fetcher())
        assert report.ingested == 2
        assert [c[2] for c in pipeline.calls] == ["2024-01-01", "2024-05-01"]

    @pytest.mark.asyncio
    async def test_version_conflict_propagates_no_commit_temp_removed(self) -> None:
        state = InMemorySyncState()
        source = _FakeSource([_item()])
        pipeline = _FakePipeline(error=VersionConflictError("race"))
        with pytest.raises(VersionConflictError, match="race"):
            await sync_sharepoint(source, state, pipeline, _Fetcher())
        assert source.committed == 0
        assert await state.get_item_key("tenant-a", "d1", "i1") is None
        assert pipeline.temp_paths and not pipeline.temp_paths[0].exists()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "make_error",
        [
            lambda: IngestionError("document has no extractable text"),
            lambda: _double_wrapped(ValueError("bad content")),
        ],
        ids=["plain", "double-wrapped-permanent"],
    )
    async def test_permanent_ingestion_error_dead_lettered(self, make_error: Any) -> None:
        state = InMemorySyncState()
        source = _FakeSource([_item()])
        pipeline = _FakePipeline(error=make_error())
        report = await sync_sharepoint(source, state, pipeline, _Fetcher())
        assert report.failed == 1 and report.ingested == 0
        assert await state.get_item_key("tenant-a", "d1", "i1") == "etag-1"
        assert source.committed == 1
        assert pipeline.temp_paths and not pipeline.temp_paths[0].exists()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "make_raiser",
        [
            lambda: _raise_double(OSError("disk full")),
            lambda: _raise_double(SQLAlchemyError("db")),
            lambda: _raise_direct(OSError("disk full")),
            lambda: _raise_context_oserror(),
        ],
        ids=["double-oserror", "double-sqlalchemy", "direct-cause", "context-only"],
    )
    async def test_transient_ingestion_errors_propagate(self, make_raiser: Any) -> None:
        state = InMemorySyncState()
        source = _FakeSource([_item()])
        pipeline = _FakePipeline(error=make_raiser)
        with pytest.raises(IngestionError, match="outer"):
            await sync_sharepoint(source, state, pipeline, _Fetcher())
        assert source.committed == 0
        assert await state.get_item_key("tenant-a", "d1", "i1") is None
        assert pipeline.temp_paths and not pipeline.temp_paths[0].exists()

    @pytest.mark.asyncio
    async def test_temp_write_failure_unlinks_and_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        created: list[Path] = []
        real_ntf = tempfile.NamedTemporaryFile

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            handle = real_ntf(*args, **kwargs)
            created.append(Path(handle.name))
            return handle

        monkeypatch.setattr(tempfile, "NamedTemporaryFile", wrapper)
        state = InMemorySyncState()
        source = _FakeSource([_item()])
        pipeline = _FakePipeline()
        fetch = _Fetcher(content=123)  # handle.write(int) -> TypeError
        with pytest.raises(TypeError):
            await sync_sharepoint(source, state, pipeline, fetch)  # type: ignore[arg-type]
        assert pipeline.calls == []
        assert source.committed == 0
        assert created and not created[0].exists()

    @pytest.mark.asyncio
    async def test_fetch_failure_propagates_no_commit(self) -> None:
        async def bad_fetch(item: DriveItem, version: SharePointVersion) -> bytes:
            raise RuntimeError("graph down")

        state = InMemorySyncState()
        source = _FakeSource([_item()])
        with pytest.raises(RuntimeError, match="graph down"):
            await sync_sharepoint(source, state, _FakePipeline(), bad_fetch)
        assert source.committed == 0


class TestRemainingBranchesSolo:
    """Branches also covered by older suites, asserted here for completeness."""

    @pytest.mark.asyncio
    async def test_oversize_rejected_before_parse(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "max_ingest_bytes", 1)
        pipe, _ = _pipeline(tmp_path)
        with pytest.raises(IngestionError, match="ingest file too large"):
            await pipe.ingest_document(_source(tmp_path), "Doc", date(2024, 1, 1))

    @pytest.mark.asyncio
    async def test_blank_text_rejected(self, tmp_path: Path, monkeypatch: Any) -> None:
        pipe, _ = _pipeline(tmp_path)
        _stub_doc(pipe)
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed("  \n "))
        with pytest.raises(IngestionError, match="no extractable text"):
            await pipe.ingest_document(_source(tmp_path), "Doc", date(2024, 1, 1), version_no=1)

    @pytest.mark.asyncio
    async def test_dedup_hit_backfills_and_returns(self, tmp_path: Path, monkeypatch: Any) -> None:
        pipe, _ = _pipeline(tmp_path)
        existing = _version(vid=11)
        _stub_doc(pipe, existing=existing)
        pipe._backfill_embeddings = AsyncMock()  # type: ignore[method-assign]
        monkeypatch.setattr(pipeline_mod, "parse_document", lambda _p: _parsed())
        monkeypatch.setattr(pipeline_mod, "compute_file_hash", lambda _p: "a" * 64)
        result = await pipe.ingest_document(
            _source(tmp_path), "Doc", date(2024, 1, 1), version_no=1
        )
        assert result is existing
        pipe._backfill_embeddings.assert_awaited_once_with(existing)  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("scalar", "expected"), [(2, 3), (None, 1), (0, 1)])
    async def test_get_next_version_no(self, tmp_path: Path, scalar: Any, expected: int) -> None:
        session = _session(execute=AsyncMock(return_value=_result(scalar=scalar)))
        pipe, _ = _pipeline(tmp_path, session)
        assert await pipe._get_next_version_no(1) == expected

    @pytest.mark.asyncio
    @pytest.mark.parametrize("found", [True, False])
    async def test_find_version_by_hash(self, tmp_path: Path, found: bool) -> None:
        existing = _version(vid=5) if found else None
        session = _session(execute=AsyncMock(return_value=_result(scalar=existing)))
        pipe, _ = _pipeline(tmp_path, session)
        assert await pipe._find_version_by_hash(1, "h") is existing

    @pytest.mark.asyncio
    async def test_ingest_folder_missing(self, tmp_path: Path) -> None:
        pipe, _ = _pipeline(tmp_path)
        with pytest.raises(IngestionError, match="Folder not found"):
            await pipe.ingest_folder(tmp_path / "missing", "Doc", date(2024, 1, 1))

    @pytest.mark.asyncio
    async def test_sharepoint_dry_run_versions_continue_and_multi_item_loop(self) -> None:
        # Dry-run: versions counted, loop `continue` per version, nothing fetched.
        state = InMemorySyncState()
        source = _FakeSource(
            [_item("i1"), _item("i2")], versions=[_sversion("v1"), _sversion("v2")]
        )
        fetch = _Fetcher()
        report = await sync_sharepoint(source, state, _FakePipeline(), fetch, dry_run=True)
        assert report.items == 2 and report.versions == 4 and report.ingested == 0
        assert fetch.calls == [] and source.committed == 0
        # Real run over two items exercises the for-loop back-edge to the next item.
        state2 = InMemorySyncState()
        source2 = _FakeSource([_item("i1"), _item("i2", name="sheet.xlsx")])
        pipeline2 = _FakePipeline()
        report2 = await sync_sharepoint(source2, state2, pipeline2, _Fetcher())
        assert report2.items == 2 and report2.ingested == 1 and report2.skipped == 1

    def test_snapshot_invalid_filename_and_missing_source(self, tmp_path: Path) -> None:
        snap = Snapshot(data_dir=tmp_path / "data")
        for bad in ("", ".", "..", "a/b.md", "a\\b.md", "x\x00y.md"):
            with pytest.raises(SnapshotError):
                Snapshot._safe_filename(bad)
        with pytest.raises(SnapshotError, match="Source file not found"):
            snap.create_snapshot(tmp_path / "missing.md", 1, 1)

    def test_snapshot_get_found_missing_delete_and_list_missing(self, tmp_path: Path) -> None:
        snap = Snapshot(data_dir=tmp_path / "data")
        assert snap.get_snapshot_path(999, 999) is None
        assert snap.list_snapshots(999) == []
        assert snap.delete_snapshot(999, 999) is False
        src = _source(tmp_path)
        _hash, path_str = snap.create_snapshot(src, 1, 1, tenant_id="tenant-a")
        found = snap.get_snapshot_path(1, 1, tenant_id="tenant-a")
        assert found == Path(path_str)
        assert snap.delete_snapshot(1, 1, tenant_id="tenant-a") is True
        assert not Path(path_str).exists()

    def test_hash_helpers(self, tmp_path: Path) -> None:
        from palimpsesto.ingest.hash import compute_bytes_hash, compute_text_hash

        assert compute_text_hash("héllo") == hashlib.sha256("héllo".encode()).hexdigest()
        assert compute_bytes_hash(b"\x00\x01") == hashlib.sha256(b"\x00\x01").hexdigest()


def _double_wrapped(inner: BaseException) -> IngestionError:
    try:
        raise inner
    except BaseException as first:
        try:
            raise RuntimeError("mid") from first
        except RuntimeError as second:
            exc = IngestionError("outer")
            exc.__cause__ = second
            exc.__suppress_context__ = True
            return exc
    raise AssertionError("unreachable")


def _raise_double(inner: BaseException) -> Any:
    def _raiser() -> None:
        try:
            raise inner
        except BaseException as first:
            try:
                raise RuntimeError("mid") from first
            except RuntimeError as second:
                raise IngestionError("outer") from second

    return _raiser


def _raise_direct(cause: BaseException) -> Any:
    def _raiser() -> None:
        raise IngestionError("outer") from cause

    return _raiser


def _raise_context_oserror() -> None:
    try:
        raise OSError("disk full")
    except OSError:
        raise IngestionError("outer")


@pytest.fixture(autouse=True)
def _restore_settings_attrs() -> Any:
    """Guard global settings against monkeypatch leaks from this module."""
    saved_dim = settings.embedding_dim
    saved_max = settings.max_ingest_bytes
    yield
    object.__setattr__(settings, "embedding_dim", saved_dim)
    object.__setattr__(settings, "max_ingest_bytes", saved_max)

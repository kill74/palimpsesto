"""Tests for the multipart version-upload endpoint and its staging helpers.

Handlers are called directly with a fake tenant session (queued
``Document`` / existing-version results) and a monkeypatched
``IngestionPipeline``/``notify`` in the documents module namespace, so no
HTTP client, RBAC registration or database is involved.
"""

from __future__ import annotations

from datetime import date
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import UploadFile

from palimpsesto.api.routes import documents as documents_module
from palimpsesto.api.routes.documents import (
    _stage_upload_file,
    _tenant_incoming_root,
    _upload_suffix,
    upload_version,
)
from palimpsesto.config import settings
from palimpsesto.db.models import Document
from palimpsesto.ingest.pipeline import IngestionError, VersionConflictError
from palimpsesto.notifications import VERSION_CREATED

VALID_FROM = date(2024, 1, 1)


class _Res:
    """Minimal scalar-result stand-in for a queued ``execute`` answer."""

    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value


class _FakeSession:
    """Async session serving queued results, one per ``execute`` call."""

    def __init__(self, results: list[Any]) -> None:
        self.results = list(results)

    async def execute(self, *_args: Any, **_kwargs: Any) -> _Res:
        return _Res(self.results.pop(0))

    async def refresh(self, _obj: Any) -> None:
        return None


class _ChunkedUpload:
    """Upload stand-in returning preset chunks regardless of read size."""

    def __init__(self, filename: str, chunks: list[bytes]) -> None:
        self.filename = filename
        self._chunks = list(chunks)
        self.read_sizes: list[int] = []

    async def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        return self._chunks.pop(0) if self._chunks else b""


def _document() -> Document:
    doc = Document(title="Regulamento", source_uri="https://example.test/reg")
    doc.id = 1
    return doc


def _version() -> SimpleNamespace:
    return SimpleNamespace(id=7, version_no=2, status="vigente")


def _request(tenant_id: Any = None, *, principal: bool = True) -> SimpleNamespace:
    if not principal:
        return SimpleNamespace(state=SimpleNamespace())
    return SimpleNamespace(state=SimpleNamespace(principal=SimpleNamespace(tenant_id=tenant_id)))


def _upload(filename: str = "doc.md", content: bytes = b"# Titulo\n") -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(content))


def _install_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    captured: dict[str, Any],
    *,
    error: BaseException | None = None,
    version: Any = None,
) -> None:
    """Replace the documents-module pipeline with a capturing fake."""

    class _FakePipeline:
        def __init__(self, db: Any) -> None:
            captured["db"] = db

        async def ingest_document(self, **kwargs: Any) -> Any:
            captured.update(kwargs)
            file_path = kwargs["file_path"]
            captured["parent"] = file_path.parent
            captured["suffix"] = file_path.suffix
            captured["content"] = file_path.read_bytes()
            captured["existed_during_ingest"] = file_path.exists()
            if error is not None:
                raise error
            return version if version is not None else _version()

    monkeypatch.setattr(documents_module, "IngestionPipeline", _FakePipeline)


def _install_notify(monkeypatch: pytest.MonkeyPatch, captured: list[Any]) -> None:
    async def _notify(event: Any, payload: Any) -> None:
        captured.append((event, payload))

    monkeypatch.setattr(documents_module, "notify", _notify)


def _point_settings_at(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    max_ingest_bytes: int = 50 * 1024 * 1024,
    default_tenant: str = "default",
) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "max_ingest_bytes", max_ingest_bytes)
    monkeypatch.setattr(settings, "default_tenant", default_tenant)


def _assert_no_staged_files(tmp_path: Path) -> None:
    assert list(tmp_path.rglob(".upload-*")) == []


# ---------------------------------------------------------------------------
# _upload_suffix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("a.pdf", ".pdf"),
        ("a.PDF", ".pdf"),
        ("a.docx", ".docx"),
        ("a.md", ".md"),
        ("a.txt", ".txt"),
        ("a.text", ".text"),
        ("a.html", ".html"),
        ("a.htm", ".htm"),
        ("dir.with.dots/Report.HTML", ".html"),
    ],
)
def test_upload_suffix_allows_supported_types(filename: str, expected: str) -> None:
    assert _upload_suffix(filename) == expected


@pytest.mark.parametrize(
    "filename", ["evil.exe", "image.png", "archive.tar.gz", "no-extension", "", ".md", None]
)
def test_upload_suffix_rejects_unsupported_types(filename: str | None) -> None:
    with pytest.raises(HTTPException) as exc_info:
        _upload_suffix(filename)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "unsupported file type"


# ---------------------------------------------------------------------------
# _tenant_incoming_root
# ---------------------------------------------------------------------------


def test_tenant_root_uses_principal_tenant_and_creates_dir(tmp_path: Path) -> None:
    root = _tenant_incoming_root(_request("acme"), tmp_path, "default")

    assert root == tmp_path / "acme" / "incoming"
    assert root.is_dir()


@pytest.mark.parametrize(
    "http_request",
    [
        _request(principal=False),
        _request(None),
        _request(""),
        _request(123),
    ],
)
def test_tenant_root_falls_back_to_default_tenant(tmp_path: Path, http_request: Any) -> None:
    root = _tenant_incoming_root(http_request, tmp_path, "fallback")

    assert root == tmp_path / "fallback" / "incoming"
    assert root.is_dir()


# ---------------------------------------------------------------------------
# _stage_upload_file
# ---------------------------------------------------------------------------


async def test_stage_upload_streams_chunks_to_temp_file(tmp_path: Path) -> None:
    upload = _ChunkedUpload("notes.md", [b"# Ola", b" mundo", b"!"])

    staged = await _stage_upload_file(upload, tmp_path, ".md", max_bytes=1024)  # type: ignore[arg-type]

    assert staged.parent == tmp_path
    assert staged.name.startswith(".upload-")
    assert staged.suffix == ".md"
    assert staged.read_bytes() == b"# Ola mundo!"
    # 3 data chunks + the terminating empty read, all at 1 MiB.
    assert upload.read_sizes == [1 << 20] * 4


async def test_stage_upload_allows_exactly_max_bytes(tmp_path: Path) -> None:
    upload = _ChunkedUpload("a.txt", [b"12345"])

    staged = await _stage_upload_file(upload, tmp_path, ".txt", max_bytes=5)  # type: ignore[arg-type]

    assert staged.read_bytes() == b"12345"


async def test_stage_upload_over_cap_deletes_temp_and_raises_413(tmp_path: Path) -> None:
    upload = _ChunkedUpload("big.pdf", [b"12345", b"6", b"never read"])

    with pytest.raises(HTTPException) as exc_info:
        await _stage_upload_file(upload, tmp_path, ".pdf", max_bytes=5)  # type: ignore[arg-type]

    assert exc_info.value.status_code == 413
    assert exc_info.value.detail == "file exceeds maximum ingest size"
    _assert_no_staged_files(tmp_path)


async def test_stage_upload_empty_file_stages_zero_bytes(tmp_path: Path) -> None:
    upload = _ChunkedUpload("empty.md", [])

    staged = await _stage_upload_file(upload, tmp_path, ".md", max_bytes=5)  # type: ignore[arg-type]

    assert staged.exists()
    assert staged.read_bytes() == b""


# ---------------------------------------------------------------------------
# upload_version handler (direct calls)
# ---------------------------------------------------------------------------


async def _call(
    session: _FakeSession,
    *,
    file: Any = None,
    version_no: int = 2,
    valid_from: date = VALID_FROM,
    valid_to: date | None = None,
    request: Any = None,
) -> Any:
    return await upload_version(
        document_id=1,
        http_request=request if request is not None else _request("acme"),
        file=file if file is not None else _upload(),
        version_no=version_no,
        valid_from=valid_from,
        valid_to=valid_to,
        db=session,  # type: ignore[arg-type]
    )


async def test_upload_missing_document_is_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_settings_at(monkeypatch, tmp_path)
    captured: dict[str, Any] = {}
    _install_pipeline(monkeypatch, captured)

    with pytest.raises(HTTPException) as exc_info:
        await _call(_FakeSession([None]))

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Document not found"
    assert captured == {}


async def test_upload_existing_version_is_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_settings_at(monkeypatch, tmp_path)
    existing = SimpleNamespace(id=3, version_no=2)
    captured: dict[str, Any] = {}
    _install_pipeline(monkeypatch, captured)

    with pytest.raises(HTTPException) as exc_info:
        await _call(_FakeSession([_document(), existing]))

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "Version 2 already exists for this document"
    assert captured == {}


@pytest.mark.parametrize(
    "valid_from,valid_to",
    [(date(2024, 1, 1), date(2024, 1, 1)), (date(2024, 1, 2), date(2024, 1, 1))],
)
async def test_upload_non_positive_interval_is_422(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    valid_from: date,
    valid_to: date,
) -> None:
    _point_settings_at(monkeypatch, tmp_path)
    captured: dict[str, Any] = {}
    _install_pipeline(monkeypatch, captured)

    with pytest.raises(HTTPException) as exc_info:
        await _call(_FakeSession([_document(), None]), valid_from=valid_from, valid_to=valid_to)

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "valid_to must be after valid_from"
    assert captured == {}


async def test_upload_bad_suffix_is_400(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _point_settings_at(monkeypatch, tmp_path)
    captured: dict[str, Any] = {}
    _install_pipeline(monkeypatch, captured)

    with pytest.raises(HTTPException) as exc_info:
        await _call(_FakeSession([_document(), None]), file=_upload("evil.exe", b"x"))

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "unsupported file type"
    assert captured == {}
    _assert_no_staged_files(tmp_path)


async def test_upload_over_size_cap_is_413_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_settings_at(monkeypatch, tmp_path, max_ingest_bytes=4)
    captured: dict[str, Any] = {}
    _install_pipeline(monkeypatch, captured)

    with pytest.raises(HTTPException) as exc_info:
        await _call(_FakeSession([_document(), None]), file=_upload("doc.md", b"12345"))

    assert exc_info.value.status_code == 413
    assert exc_info.value.detail == "file exceeds maximum ingest size"
    assert captured == {}
    _assert_no_staged_files(tmp_path)


async def test_upload_version_conflict_is_retryable_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_settings_at(monkeypatch, tmp_path)
    captured: dict[str, Any] = {}
    _install_pipeline(monkeypatch, captured, error=VersionConflictError("concurrent change"))

    with pytest.raises(HTTPException) as exc_info:
        await _call(_FakeSession([_document(), None]))

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "concurrent version change for this document; retry"
    assert captured["existed_during_ingest"] is True
    _assert_no_staged_files(tmp_path)


async def test_upload_ingestion_error_is_sanitized_400(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_settings_at(monkeypatch, tmp_path)
    captured: dict[str, Any] = {}
    _install_pipeline(monkeypatch, captured, error=IngestionError("secret parse detail"))

    with pytest.raises(HTTPException) as exc_info:
        await _call(_FakeSession([_document(), None]))

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "failed to ingest document"
    assert "secret parse detail" not in str(exc_info.value.detail)
    _assert_no_staged_files(tmp_path)


async def test_upload_ingestion_error_with_sqlalchemy_cause_is_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_settings_at(monkeypatch, tmp_path)
    error = IngestionError("boom")
    error.__cause__ = SQLAlchemyError("db down")
    captured: dict[str, Any] = {}
    _install_pipeline(monkeypatch, captured, error=error)

    with pytest.raises(HTTPException) as exc_info:
        await _call(_FakeSession([_document(), None]))

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "ingestion backend unavailable"
    _assert_no_staged_files(tmp_path)


async def test_upload_success_ingests_staged_file_and_notifies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_settings_at(monkeypatch, tmp_path)
    captured: dict[str, Any] = {}
    version = _version()
    _install_pipeline(monkeypatch, captured, version=version)
    notifications: list[Any] = []
    _install_notify(monkeypatch, notifications)
    content = b"# Regulamento\n\nTexto aprovado.\n"
    valid_to = date(2025, 1, 1)

    result = await _call(
        _FakeSession([_document(), None]),
        file=_upload("reg.md", content),
        valid_to=valid_to,
    )

    assert result is version
    assert captured["title"] == "Regulamento"
    assert captured["source_uri"] == "https://example.test/reg"
    assert captured["version_no"] == 2
    assert captured["valid_from"] == VALID_FROM
    assert captured["valid_to"] == valid_to
    assert captured["content"] == content
    assert captured["suffix"] == ".md"
    assert captured["parent"] == tmp_path / "acme" / "incoming"
    assert captured["existed_during_ingest"] is True
    assert notifications == [
        (
            VERSION_CREATED,
            {"version_id": 7, "document_id": 1, "version_no": 2, "status": "vigente"},
        )
    ]
    _assert_no_staged_files(tmp_path)


async def test_upload_without_principal_uses_default_tenant_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_settings_at(monkeypatch, tmp_path, default_tenant="fallback")
    captured: dict[str, Any] = {}
    _install_pipeline(monkeypatch, captured)

    await _call(
        _FakeSession([_document(), None]),
        file=_upload("doc.html", b"<p>x</p>"),
        request=_request(principal=False),
    )

    assert captured["parent"] == tmp_path / "fallback" / "incoming"
    assert captured["suffix"] == ".html"
    _assert_no_staged_files(tmp_path)

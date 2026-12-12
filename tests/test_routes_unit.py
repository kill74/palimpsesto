"""Unit tests for documents/diff/contradictions route branches (fake DB)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from palimpsesto.api import main as main_module
from palimpsesto.api.routes import diff as diff_module
from palimpsesto.api.routes import documents as documents_module
from palimpsesto.db.models import (
    Contradiction,
    ContradictionStatus,
    Document,
    DocumentVersion,
)
from palimpsesto.db.session import get_db
from palimpsesto.ingest.pipeline import IngestionError, VersionConflictError
from palimpsesto.temporal.analyzer import TemporalError

NOW = datetime(2025, 1, 1, tzinfo=UTC)


class _Res:
    rowcount = 1

    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value

    def scalar(self) -> Any:
        return self.value

    def scalars(self) -> _Res:
        return self

    def all(self) -> Any:
        return self.value if isinstance(self.value, list) else []


class _SavepointCM:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeSession:
    def __init__(self, results: list[Any]) -> None:
        self.results = list(results)
        self.deleted: list[Any] = []

    async def execute(self, *_a: Any, **_k: Any) -> _Res:
        return _Res(self.results.pop(0))

    def add(self, _obj: Any) -> None:
        return None

    def begin_nested(self) -> _SavepointCM:
        return _SavepointCM()

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = 1
        if getattr(obj, "created_at", None) is None:
            obj.created_at = NOW
        if getattr(obj, "updated_at", None) is None:
            obj.updated_at = NOW

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)


def _client(session: _FakeSession) -> TestClient:
    async def _db() -> Any:
        yield session

    main_module.app.dependency_overrides[get_db] = _db
    return TestClient(main_module.app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _clear_overrides() -> Any:
    yield
    main_module.app.dependency_overrides.clear()


def _document(doc_id: int = 1) -> Document:
    doc = Document(title="Regulamento", source_uri=None)
    doc.id = doc_id
    doc.created_at = NOW
    doc.updated_at = NOW
    return doc


def _version(version_id: int = 1, version_no: int = 1) -> DocumentVersion:
    v = DocumentVersion(
        document_id=1,
        version_no=version_no,
        content_hash="a" * 64,
        valid_from=date(2024, 1, 1),
        status="vigente",
        raw_path=None,
    )
    v.id = version_id
    v.ingested_at = NOW
    v.supersedes_id = None
    return v


def _tenant_incoming_file(tenant_id: str, filename: str = "doc.md") -> Path:
    """Create (and parent dirs for) a file under ``<tenant>/incoming``."""
    from palimpsesto.config import settings

    path = Path(settings.data_dir) / tenant_id / "incoming" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _contradiction(
    cid: int = 1, status: ContradictionStatus = ContradictionStatus.PENDENTE
) -> Contradiction:
    c = Contradiction(
        chunk_a_id=1, chunk_b_id=2, nli_score=0.5, status=status, created_at=NOW, updated_at=NOW
    )
    c.id = cid
    c.nli_label = None
    c.reviewed_by = None
    c.reviewed_at = None
    c.nli_status = "ok"
    c.mode = "nli_only"
    c.nli_score_ab = None
    c.nli_score_ba = None
    c.as_of = None
    c.signals = None
    return c


# ---------------- documents ----------------


def test_create_document_conflict() -> None:
    client = _client(_FakeSession([_document()]))
    response = client.post("/documents", json={"title": "Regulamento"})
    assert response.status_code == 409


def test_get_document_404() -> None:
    client = _client(_FakeSession([None]))
    assert client.get("/documents/99").status_code == 404


def test_list_documents() -> None:
    client = _client(_FakeSession([[_document()]]))
    response = client.get("/documents")
    assert response.status_code == 200 and len(response.json()) == 1


def test_create_version_document_404(tmp_path: Path) -> None:
    client = _client(_FakeSession([None]))
    payload = {"version_no": 1, "valid_from": "2024-01-01", "file_path": str(tmp_path / "x.md")}
    assert client.post("/documents/1/versions", json=payload).status_code == 404


def test_create_version_path_traversal(tmp_path: Path) -> None:
    client = _client(_FakeSession([_document(), None]))
    payload = {"version_no": 1, "valid_from": "2024-01-01", "file_path": "/etc/passwd"}
    response = client.post("/documents/1/versions", json=payload)
    assert response.status_code == 400
    assert "data directory" in response.json()["detail"]


def test_create_version_missing_file() -> None:
    from palimpsesto.config import settings

    missing = (
        Path(settings.data_dir).resolve()
        / settings.default_tenant
        / "incoming"
        / "definitely-missing.md"
    )
    client = _client(_FakeSession([_document(), None]))
    payload = {"version_no": 1, "valid_from": "2024-01-01", "file_path": str(missing)}
    response = client.post("/documents/1/versions", json=payload)
    assert response.status_code == 400
    assert "File not found" in response.json()["detail"]


def test_create_version_duplicate() -> None:
    client = _client(_FakeSession([_document(), _version()]))
    payload = {"version_no": 1, "valid_from": "2024-01-01", "file_path": "data/x.md"}
    response = client.post("/documents/1/versions", json=payload)
    assert response.status_code == 409


def test_create_version_ingestion_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from palimpsesto.config import settings

    path = _tenant_incoming_file(settings.default_tenant, "ingest-test.md")
    path.write_text("conteúdo", encoding="utf-8")

    async def _boom(*_a: Any, **_k: Any) -> Any:
        raise IngestionError("bad parse")

    monkeypatch.setattr(documents_module.IngestionPipeline, "ingest_document", _boom)
    client = _client(_FakeSession([_document(), None]))
    payload = {"version_no": 1, "valid_from": "2024-01-01", "file_path": str(path)}
    response = client.post("/documents/1/versions", json=payload)
    assert response.status_code == 400
    # Sanitized fixed detail: internal error text never reaches the client.
    assert response.json()["detail"] == "failed to ingest document"
    assert "bad parse" not in response.text


def test_create_version_conflict_is_409(monkeypatch: pytest.MonkeyPatch) -> None:
    from palimpsesto.config import settings

    path = _tenant_incoming_file(settings.default_tenant, "ingest-test.md")
    path.write_text("conteúdo", encoding="utf-8")

    async def _boom(*_a: Any, **_k: Any) -> Any:
        raise VersionConflictError("concurrent version change")

    monkeypatch.setattr(documents_module.IngestionPipeline, "ingest_document", _boom)
    client = _client(_FakeSession([_document(), None]))
    payload = {"version_no": 1, "valid_from": "2024-01-01", "file_path": str(path)}
    response = client.post("/documents/1/versions", json=payload)
    assert response.status_code == 409
    assert "retry" in response.json()["detail"]


# ---------------- tenant ingest root ----------------


def test_resolve_ingest_path_inside_tenant_root(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    incoming = data_dir / "tenant-a" / "incoming"
    incoming.mkdir(parents=True)
    file = incoming / "doc.md"
    file.write_text("conteúdo", encoding="utf-8")

    resolved = documents_module._resolve_ingest_path(str(file), data_dir, "tenant-a")

    assert resolved == file.resolve()


def test_resolve_ingest_path_other_tenant_rejected(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    incoming = data_dir / "tenant-b" / "incoming"
    incoming.mkdir(parents=True)
    file = incoming / "doc.md"
    file.write_text("conteúdo", encoding="utf-8")

    with pytest.raises(HTTPException) as exc_info:
        documents_module._resolve_ingest_path(str(file), data_dir, "tenant-a")

    assert exc_info.value.status_code == 400
    assert "data directory" in str(exc_info.value.detail)
    assert "data directory/tenant-a/incoming" in str(exc_info.value.detail)


def test_resolve_ingest_path_snapshots_tree_rejected(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    snap_dir = data_dir / "snapshots" / "default" / "1" / "v1"
    snap_dir.mkdir(parents=True)
    file = snap_dir / "doc.md"
    file.write_text("conteúdo", encoding="utf-8")

    with pytest.raises(HTTPException) as exc_info:
        documents_module._resolve_ingest_path(str(file), data_dir, "default")

    assert exc_info.value.status_code == 400
    assert "data directory" in str(exc_info.value.detail)


def test_resolve_ingest_path_outside_data_dir_rejected(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    file = tmp_path / "outside.md"
    file.write_text("conteúdo", encoding="utf-8")

    with pytest.raises(HTTPException) as exc_info:
        documents_module._resolve_ingest_path(str(file), data_dir, "tenant-a")

    assert exc_info.value.status_code == 400
    assert "data directory" in str(exc_info.value.detail)


def test_resolve_ingest_path_missing_inside_tenant_root(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    (data_dir / "tenant-a" / "incoming").mkdir(parents=True)
    missing = data_dir / "tenant-a" / "incoming" / "missing.md"

    with pytest.raises(HTTPException) as exc_info:
        documents_module._resolve_ingest_path(str(missing), data_dir, "tenant-a")

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == f"File not found: {missing}"


def test_create_version_other_tenant_path_rejected_via_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from palimpsesto.config import settings

    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)
    file = data_dir / "other-tenant" / "incoming" / "doc.md"
    file.parent.mkdir(parents=True)
    file.write_text("conteúdo", encoding="utf-8")

    client = _client(_FakeSession([_document(), None]))
    payload = {"version_no": 1, "valid_from": "2024-01-01", "file_path": str(file)}
    response = client.post("/documents/1/versions", json=payload)

    assert response.status_code == 400
    assert "data directory" in response.json()["detail"]
    assert f"data directory/{settings.default_tenant}/incoming" in response.json()["detail"]


def test_create_version_snapshots_path_rejected_via_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from palimpsesto.config import settings

    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)
    file = data_dir / "snapshots" / settings.default_tenant / "1" / "v1" / "doc.md"
    file.parent.mkdir(parents=True)
    file.write_text("conteúdo", encoding="utf-8")

    client = _client(_FakeSession([_document(), None]))
    payload = {"version_no": 1, "valid_from": "2024-01-01", "file_path": str(file)}
    response = client.post("/documents/1/versions", json=payload)

    assert response.status_code == 400
    assert "data directory" in response.json()["detail"]


async def test_create_version_uses_principal_tenant_for_ingest_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Direct call: the principal's tenant selects the ingest root."""
    from types import SimpleNamespace

    from palimpsesto.api.routes.documents import create_version
    from palimpsesto.api.schemas import VersionCreate
    from palimpsesto.config import settings

    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)
    file = data_dir / "tenant-a" / "incoming" / "doc.md"
    file.parent.mkdir(parents=True)
    file.write_text("conteúdo", encoding="utf-8")

    seen: dict[str, Any] = {}

    async def _capture(_self: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise IngestionError("bad parse")

    monkeypatch.setattr(documents_module.IngestionPipeline, "ingest_document", _capture)
    request = SimpleNamespace(
        state=SimpleNamespace(principal=SimpleNamespace(tenant_id="tenant-a"))
    )

    with pytest.raises(HTTPException) as exc_info:
        await create_version(
            document_id=1,
            version=VersionCreate(version_no=1, valid_from=date(2024, 1, 1), file_path=str(file)),
            http_request=request,  # type: ignore[arg-type]
            db=_FakeSession([_document(), None]),  # type: ignore[arg-type]
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "failed to ingest document"
    assert seen["file_path"] == file.resolve()

    # The same principal cannot ingest from another tenant's tree.
    seen.clear()
    other = data_dir / "tenant-b" / "incoming" / "doc.md"
    other.parent.mkdir(parents=True)
    other.write_text("conteúdo", encoding="utf-8")
    with pytest.raises(HTTPException) as exc_info:
        await create_version(
            document_id=1,
            version=VersionCreate(version_no=1, valid_from=date(2024, 1, 1), file_path=str(other)),
            http_request=request,  # type: ignore[arg-type]
            db=_FakeSession([_document(), None]),  # type: ignore[arg-type]
        )

    assert exc_info.value.status_code == 400
    assert "data directory/tenant-a/incoming" in str(exc_info.value.detail)
    assert seen == {}


async def test_create_version_no_principal_falls_back_to_default_tenant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Direct call without a principal uses settings.default_tenant."""
    from types import SimpleNamespace

    from palimpsesto.api.routes.documents import create_version
    from palimpsesto.api.schemas import VersionCreate
    from palimpsesto.config import settings

    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)
    incoming = data_dir / settings.default_tenant / "incoming"
    incoming.mkdir(parents=True)
    target = incoming / "doc.md"
    target.write_text("conteúdo", encoding="utf-8")

    seen: dict[str, Any] = {}

    async def _capture(_self: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise IngestionError("bad parse")

    monkeypatch.setattr(documents_module.IngestionPipeline, "ingest_document", _capture)
    request = SimpleNamespace(state=SimpleNamespace())

    with pytest.raises(HTTPException) as exc_info:
        await create_version(
            document_id=1,
            version=VersionCreate(version_no=1, valid_from=date(2024, 1, 1), file_path=str(target)),
            http_request=request,  # type: ignore[arg-type]
            db=_FakeSession([_document(), None]),  # type: ignore[arg-type]
        )

    assert exc_info.value.status_code == 400
    assert seen["file_path"] == target.resolve()


def test_delete_document_404() -> None:
    client = _client(_FakeSession([None]))
    assert client.delete("/documents/1").status_code == 404


def test_get_version_404() -> None:
    client = _client(_FakeSession([None]))
    assert client.get("/documents/1/versions/2").status_code == 404


# ---------------- diff ----------------


def test_diff_version_not_found() -> None:
    client = _client(_FakeSession([None, None]))
    assert (
        client.get("/diff", params={"doc": 1, "from_version": 1, "to_version": 2}).status_code
        == 404
    )


def test_diff_temporal_error_is_400(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom(*_a: Any, **_k: Any) -> Any:
        raise TemporalError("invalid versions")

    monkeypatch.setattr(diff_module.TemporalAnalyzer, "diff_versions", _boom)
    client = _client(_FakeSession([_version(1, 1), _version(2, 2)]))
    response = client.get("/diff", params={"doc": 1, "from_version": 1, "to_version": 2})
    assert response.status_code == 400


def test_diff_unexpected_error_is_500(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("kaboom")

    monkeypatch.setattr(diff_module.TemporalAnalyzer, "diff_versions", _boom)
    client = _client(_FakeSession([_version(1, 1), _version(2, 2)]))
    response = client.get("/diff", params={"doc": 1, "from_version": 1, "to_version": 2})
    assert response.status_code == 500
    assert "kaboom" not in response.text


# ---------------- contradictions ----------------


def test_get_contradiction_404() -> None:
    client = _client(_FakeSession([None]))
    assert client.get("/contradictions/1").status_code == 404


def test_list_invalid_status_is_400() -> None:
    client = _client(_FakeSession([]))
    assert client.get("/contradictions", params={"status": "nope"}).status_code == 400


def test_patch_404() -> None:
    client = _client(_FakeSession([None]))
    assert client.patch("/contradictions/1", json={"status": "confirmada"}).status_code == 404


def test_patch_invalid_transition_is_409() -> None:
    client = _client(_FakeSession([_contradiction(status=ContradictionStatus.RESOLVIDA)]))
    response = client.patch("/contradictions/1", json={"status": "confirmada"})
    assert response.status_code == 409


def test_delete_contradiction_404() -> None:
    client = _client(_FakeSession([None]))
    assert client.delete("/contradictions/1").status_code == 404


# ---------------- success paths ----------------


def test_create_document_success() -> None:
    client = _client(_FakeSession([None]))
    response = client.post("/documents", json={"title": "Novo"})
    assert response.status_code == 200
    assert response.json()["title"] == "Novo"


def test_get_document_success() -> None:
    client = _client(_FakeSession([_document()]))
    response = client.get("/documents/1")
    assert response.status_code == 200 and response.json()["id"] == 1


def test_list_versions_success() -> None:
    client = _client(_FakeSession([[_version()]]))
    response = client.get("/documents/1/versions")
    assert response.status_code == 200 and len(response.json()) == 1


def test_get_version_success() -> None:
    client = _client(_FakeSession([_version()]))
    response = client.get("/documents/1/versions/1")
    assert response.status_code == 200 and response.json()["version_no"] == 1


def test_delete_document_success() -> None:
    client = _client(_FakeSession([_document()]))
    assert client.delete("/documents/1").status_code == 204


def test_get_contradiction_success() -> None:
    client = _client(_FakeSession([_contradiction()]))
    assert client.get("/contradictions/1").status_code == 200


def test_list_contradictions_with_as_of() -> None:
    client = _client(_FakeSession([2, []]))
    response = client.get("/contradictions", params={"as_of": "2025-01-01"})
    assert response.status_code == 200
    assert response.json()["total"] == 2 and response.json()["contradictions"] == []


async def test_patch_invalid_status_is_400() -> None:
    from types import SimpleNamespace

    from palimpsesto.api.routes.contradictions import update_contradiction

    with pytest.raises(Exception) as exc_info:
        await update_contradiction(
            contradiction_id=1,
            update=SimpleNamespace(status="nope", reviewed_by=None),  # type: ignore[arg-type]
            http_request=SimpleNamespace(state=SimpleNamespace(principal=None)),  # type: ignore[arg-type]
            db=_FakeSession([_contradiction()]),
        )
    assert getattr(exc_info.value, "status_code", None) == 400


def test_patch_success_records_reviewer() -> None:
    # Second queued result serves the compare-and-swap UPDATE execute.
    client = _client(_FakeSession([_contradiction(), 1]))
    response = client.patch(
        "/contradictions/1", json={"status": "confirmada", "reviewed_by": "human-1"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "confirmada"
    # Attribution comes from the principal (none mode -> "anonymous"),
    # never the client-supplied reviewed_by ("human-1" is ignored).
    assert response.json()["reviewed_by"] == "anonymous"


def test_diff_success_and_post(monkeypatch: pytest.MonkeyPatch) -> None:
    from palimpsesto.temporal.analyzer import Change, DiffResult

    async def _fake_diff(self: Any, version_id_a: int, version_id_b: int) -> DiffResult:
        return DiffResult(
            version_a=_version(version_id_a, 1),
            version_b=_version(version_id_b, 2),
            changes=[Change(change_type="alterada_no_significado", section_a="s1")],
            summary="1 change",
        )

    monkeypatch.setattr(diff_module.TemporalAnalyzer, "diff_versions", _fake_diff)
    client = _client(_FakeSession([_version(1, 1), _version(2, 2)]))
    response = client.get("/diff", params={"doc": 1, "from_version": 1, "to_version": 2})
    assert response.status_code == 200
    assert response.json()["changes"][0]["change_type"] == "alterada_no_significado"

    post_client = _client(_FakeSession([_version(1, 1), _version(2, 2)]))
    posted = post_client.post("/diff", json={"document_id": 1, "from_version": 1, "to_version": 2})
    assert posted.status_code == 200

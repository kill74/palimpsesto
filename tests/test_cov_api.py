"""Targeted coverage tests for API route/schema error and edge branches.

Hermetic unit tests (fake sessions, dependency overrides, monkeypatched
collaborators) for the branches the shared route suites do not reach:
admin-data export cleanup and document erase, SharePoint failure audit,
ask low-confidence and rollback failure, contradiction idempotent
replay/CAS/delete, diff/supersedes/document SQLAlchemy-error mapping,
schema validators, lifespan startup, and the metrics summary renderer.
"""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError

from palimpsesto.api import main as main_module
from palimpsesto.api import metrics as metrics_module
from palimpsesto.api.routes import admin_data, admin_sharepoint
from palimpsesto.api.routes import ask as ask_module
from palimpsesto.api.routes import contradictions as contradictions_module  # noqa: F401
from palimpsesto.api.routes import diff as diff_module
from palimpsesto.api.routes import documents as documents_module
from palimpsesto.api.routes import supersedes as supersedes_module
from palimpsesto.api.schemas import SearchRequest, VersionCreate
from palimpsesto.db.models import Contradiction, ContradictionStatus, Document, DocumentVersion
from palimpsesto.db.session import get_db
from palimpsesto.ingest.pipeline import IngestionError
from palimpsesto.temporal.analyzer import TemporalError

NOW = datetime(2025, 1, 1, tzinfo=UTC)


def _op_error() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("db down"))


class _Res:
    def __init__(self, value: Any, rowcount: int = 1) -> None:
        self.value = value
        self.rowcount = rowcount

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
    def __init__(
        self,
        results: list[Any] | None = None,
        *,
        flush_exc: Exception | None = None,
        rollback_exc: Exception | None = None,
    ) -> None:
        self.results = list(results or [])
        self.deleted: list[Any] = []
        self.flush_exc = flush_exc
        self.rollback_exc = rollback_exc
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, *_a: Any, **_k: Any) -> _Res:
        value = self.results.pop(0)
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, _Res) else _Res(value)

    def add(self, _obj: Any) -> None:
        return None

    def begin_nested(self) -> _SavepointCM:
        return _SavepointCM()

    async def commit(self) -> None:
        self.commits += 1
        return

    async def rollback(self) -> None:
        self.rollbacks += 1
        if self.rollback_exc is not None:
            raise self.rollback_exc
        return

    async def flush(self) -> None:
        if self.flush_exc is not None:
            raise self.flush_exc
        return

    async def refresh(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = 1
        if getattr(obj, "created_at", None) is None:
            obj.created_at = NOW
        if getattr(obj, "updated_at", None) is None:
            obj.updated_at = NOW

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)


@pytest.fixture(autouse=True)
def _clear_overrides() -> Any:
    yield
    main_module.app.dependency_overrides.clear()


def _client(session: _FakeSession) -> TestClient:
    async def _db() -> Any:
        yield session

    main_module.app.dependency_overrides[get_db] = _db
    return TestClient(main_module.app, raise_server_exceptions=False)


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


def _http_request(principal: Any = None) -> Any:
    if principal is None:
        principal = SimpleNamespace(tenant_id="t1", subject="tester")
    return SimpleNamespace(state=SimpleNamespace(principal=principal))


# ---------------- admin_data ----------------


def test_enforce_tenant_no_principal_is_403() -> None:
    request = SimpleNamespace(state=SimpleNamespace())
    with pytest.raises(HTTPException) as exc_info:
        admin_data._enforce_tenant(request, "t1")  # type: ignore[arg-type]
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "tenant mismatch"


async def test_export_export_failure_cleans_temp_file_and_reraises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    real_mkstemp = tempfile.mkstemp

    def _mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        fd, name = real_mkstemp(*args, **kwargs)
        captured["fd"] = fd
        captured["path"] = Path(name)
        return fd, name

    async def _boom(_session: Any, _tenant: str, _handle: Any) -> Any:
        raise RuntimeError("export exploded")

    monkeypatch.setattr(tempfile, "mkstemp", _mkstemp)
    monkeypatch.setattr(admin_data.data_lifecycle, "export_tenant", _boom)
    with pytest.raises(RuntimeError, match="export exploded"):
        await admin_data.export_data(
            admin_data.ExportRequest(tenant="t1"),
            _http_request(),
            db=SimpleNamespace(commit=lambda: None),  # type: ignore[arg-type]
        )
    assert not Path(captured["path"]).exists()


async def test_export_audit_failure_cleans_temp_file_and_reraises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    real_mkstemp = tempfile.mkstemp

    def _mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        fd, name = real_mkstemp(*args, **kwargs)
        captured["path"] = Path(name)
        return fd, name

    async def _fake_export(_session: Any, _tenant: str, handle: Any) -> dict[str, Any]:
        handle.write('{"x": 1}\n')
        return {"tenant": "t1", "tables": {"documents": 1}}

    async def _audit_boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("audit exploded")

    monkeypatch.setattr(tempfile, "mkstemp", _mkstemp)
    monkeypatch.setattr(admin_data.data_lifecycle, "export_tenant", _fake_export)
    monkeypatch.setattr(admin_data.data_lifecycle, "write_audit", _audit_boom)
    with pytest.raises(RuntimeError, match="audit exploded"):
        await admin_data.export_data(
            admin_data.ExportRequest(tenant="t1"),
            _http_request(),
            db=SimpleNamespace(commit=lambda: None),  # type: ignore[arg-type]
        )
    assert not Path(captured["path"]).exists()


async def test_export_fdopen_failure_cleans_temp_file_and_reraises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    real_mkstemp = tempfile.mkstemp

    def _mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        fd, name = real_mkstemp(*args, **kwargs)
        captured["fd"] = fd
        captured["path"] = Path(name)
        return fd, name

    def _fdopen_boom(*_a: Any, **_k: Any) -> Any:
        raise OSError("cannot open")

    monkeypatch.setattr(tempfile, "mkstemp", _mkstemp)
    monkeypatch.setattr(admin_data.os, "fdopen", _fdopen_boom)
    with pytest.raises(OSError, match="cannot open"):
        await admin_data.export_data(
            admin_data.ExportRequest(tenant="t1"),
            _http_request(),
            db=SimpleNamespace(commit=lambda: None),  # type: ignore[arg-type]
        )
    assert not Path(captured["path"]).exists()
    with pytest.raises(OSError):
        os.fstat(captured["fd"])


async def test_erase_document_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, Any] = {}

    async def _fake_erase_doc(session: Any, tenant: str, doc_id: int, **kwargs: Any) -> Any:
        calls.update(tenant=tenant, document_id=doc_id, **kwargs)
        return {"applied": False, "document_id": doc_id}

    async def _tenant_should_not_run(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("erase_tenant must not run for a document erase")

    monkeypatch.setattr(admin_data.data_lifecycle, "erase_document", _fake_erase_doc)
    monkeypatch.setattr(admin_data.data_lifecycle, "erase_tenant", _tenant_should_not_run)
    result = await admin_data.erase_data(
        admin_data.EraseRequest(tenant="t1", document_id=42),
        _http_request(),
        db=None,  # type: ignore[arg-type]
    )
    assert result == {"applied": False, "document_id": 42}
    assert calls["document_id"] == 42
    assert calls["tenant"] == "t1"


async def test_erase_document_bad_confirm_is_400(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom(session: Any, tenant: str, doc_id: int, **_k: Any) -> Any:
        raise ValueError(f"confirmation token required: 'ERASE {tenant} {doc_id}'")

    monkeypatch.setattr(admin_data.data_lifecycle, "erase_document", _boom)
    with pytest.raises(HTTPException) as exc_info:
        await admin_data.erase_data(
            admin_data.EraseRequest(tenant="t1", document_id=7, dry_run=False, confirm="wrong"),
            _http_request(),
            db=None,  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 400


async def test_retention_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, Any] = {}

    async def _fake_retention(session: Any, tenant: str, days: int, **kwargs: Any) -> Any:
        calls.update(tenant=tenant, days=days, **kwargs)
        return {"applied": False, "removed": 0}

    monkeypatch.setattr(admin_data.data_lifecycle, "apply_retention", _fake_retention)
    result = await admin_data.apply_retention_policy(
        admin_data.RetentionRequest(tenant="t1", older_than_days=30),
        _http_request(),
        db=None,  # type: ignore[arg-type]
    )
    assert result == {"applied": False, "removed": 0}
    assert calls["tenant"] == "t1" and calls["days"] == 30
    assert calls["dry_run"] is True


async def test_retention_bad_confirm_is_400(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom(session: Any, tenant: str, days: int, **_k: Any) -> Any:
        raise ValueError(f"confirmation token required: 'RETENTION {tenant} {days}'")

    monkeypatch.setattr(admin_data.data_lifecycle, "apply_retention", _boom)
    with pytest.raises(HTTPException) as exc_info:
        await admin_data.apply_retention_policy(
            admin_data.RetentionRequest(
                tenant="t1", older_than_days=30, dry_run=False, confirm="wrong"
            ),
            _http_request(),
            db=None,  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 400
    assert "RETENTION t1 30" in str(exc_info.value.detail)


# ---------------- admin_sharepoint ----------------


class _SharePointDB:
    def __init__(self, rollback_exc: Exception | None = None) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.rollback_exc = rollback_exc

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1
        if self.rollback_exc is not None:
            raise self.rollback_exc


def _patch_sharepoint_failure(
    monkeypatch: pytest.MonkeyPatch,
    *,
    audit_exc: Exception | None = None,
) -> dict[str, Any]:
    import palimpsesto.connectors.graph as graph_module
    import palimpsesto.connectors.sharepoint as sharepoint_module
    import palimpsesto.ingest.pipeline as pipeline_module
    import palimpsesto.ingest.sharepoint_sync as sync_module
    from palimpsesto.connectors.graph import GraphError

    monkeypatch.setenv("PALIMPSESTO_GRAPH_TOKEN", "t")
    state: dict[str, Any] = {"audited": []}

    async def _fake_audit(_session: Any, **kwargs: Any) -> None:
        if audit_exc is not None:
            raise audit_exc
        state["audited"].append(kwargs)

    async def _rebind(_session: Any) -> None:
        state["rebound"] = True

    class _FakeGraph:
        def __init__(self, _token: str) -> None:
            pass

        async def __aenter__(self) -> _FakeGraph:
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def get_bytes(self, _url: str) -> bytes:
            return b"x"

    class _FakeSource:
        base_url = "https://graph.example"

        def __init__(self, _c: Any, *, site_id: str, drive_id: str, tenant_id: str) -> None:
            self.tenant_id = tenant_id

    class _Dummy:
        def __init__(self, _db: Any) -> None:
            pass

    async def _boom_sync(*_a: Any, **_k: Any) -> Any:
        raise GraphError("graph down")

    monkeypatch.setattr(admin_sharepoint, "write_audit", _fake_audit)
    monkeypatch.setattr(graph_module, "GraphClient", _FakeGraph)
    monkeypatch.setattr(sharepoint_module, "DbSyncState", _Dummy)
    monkeypatch.setattr(sharepoint_module, "SharePointDeltaSource", _FakeSource)
    monkeypatch.setattr(pipeline_module, "IngestionPipeline", _Dummy)
    monkeypatch.setattr(sync_module, "sync_sharepoint", _boom_sync)
    monkeypatch.setattr("palimpsesto.db.session.rebind_rls_tenant", _rebind)
    return state


async def test_sharepoint_sync_failure_audits_and_503(monkeypatch: pytest.MonkeyPatch) -> None:
    state = _patch_sharepoint_failure(monkeypatch)
    db = _SharePointDB()
    request = admin_sharepoint.SharePointSyncRequest(tenant="t1", site_id="s", drive_id="d")
    with pytest.raises(HTTPException) as exc_info:
        await admin_sharepoint.trigger_sync(request, _http_request(), db=db)  # type: ignore[arg-type]
    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "sharepoint sync failed"
    assert db.rollbacks == 1 and db.commits == 1
    assert state.get("rebound") is True
    assert state["audited"][0]["counts"] == {"started": 0, "error": 1}


async def test_sharepoint_sync_failure_audit_failure_still_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _patch_sharepoint_failure(monkeypatch, audit_exc=RuntimeError("audit db down"))
    db = _SharePointDB()
    request = admin_sharepoint.SharePointSyncRequest(tenant="t1", site_id="s", drive_id="d")
    with pytest.raises(HTTPException) as exc_info:
        await admin_sharepoint.trigger_sync(request, _http_request(), db=db)  # type: ignore[arg-type]
    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "sharepoint sync failed"
    assert db.rollbacks == 1 and db.commits == 0
    assert state.get("rebound") is True


async def test_sharepoint_sync_failure_rollback_failure_still_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _patch_sharepoint_failure(monkeypatch)
    db = _SharePointDB(rollback_exc=RuntimeError("rollback down"))
    request = admin_sharepoint.SharePointSyncRequest(tenant="t1", site_id="s", drive_id="d")
    with pytest.raises(HTTPException) as exc_info:
        await admin_sharepoint.trigger_sync(request, _http_request(), db=db)  # type: ignore[arg-type]
    assert exc_info.value.status_code == 503
    # Rollback failed before the audit write, so nothing was audited.
    assert state["audited"] == []


# ---------------- ask ----------------


def _ask_result(score: float) -> SimpleNamespace:
    return SimpleNamespace(
        chunk_id=1,
        document_title="Regulamento",
        version_no=1,
        section="§1",
        page=2,
        valid_from=date(2024, 1, 1),
        valid_to=None,
        text="22 dias úteis de férias.",
        score=score,
    )


class _FakeRetriever:
    hybrid_alpha = 0.5

    def __init__(self, results: list[Any], error: Exception | None = None) -> None:
        self.results = results
        self.error = error

    async def embed_query(self, _text: str) -> list[float] | None:
        return None

    async def search(self, **_kwargs: Any) -> list[Any]:
        if self.error:
            raise self.error
        return self.results


class _FakeLLM:
    async def generate(self, **_kwargs: Any) -> Any:
        return SimpleNamespace(text="resposta")


def _patch_ask(monkeypatch: pytest.MonkeyPatch, retriever: Any) -> None:
    monkeypatch.setattr(ask_module, "TemporalRetriever", lambda **_kw: retriever)
    monkeypatch.setattr(ask_module, "OllamaClient", lambda: _FakeLLM())


def test_ask_low_score_is_low_confidence(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_ask(monkeypatch, _FakeRetriever([_ask_result(0.5)]))
    client = _client(_FakeSession([[]]))
    body = client.post("/ask", json={"question": "x", "as_of": "2025-03-01"}).json()
    assert body["confidence"] == "low"


def test_ask_boundary_score_0_3_is_low(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_ask(monkeypatch, _FakeRetriever([_ask_result(0.3)]))
    client = _client(_FakeSession([[]]))
    body = client.post("/ask", json={"question": "x", "as_of": "2025-03-01"}).json()
    assert body["confidence"] == "low"
    assert body["metadata"]["top_score"] == 0.3


def test_ask_retriever_failure_with_rollback_failure_still_degrades_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_ask(monkeypatch, _FakeRetriever([], error=RuntimeError("retrieval secret")))
    client = _client(_FakeSession([], rollback_exc=RuntimeError("rollback secret")))
    response = client.post("/ask", json={"question": "x", "as_of": "2025-03-01"})
    assert response.status_code == 200
    body = response.json()
    assert body["confidence"] == "no_evidence"
    assert body["warnings"] == [
        {"type": "error", "message": "internal_error", "contradiction_id": None}
    ]
    assert body["metadata"] == {"error": "internal_error"}
    assert "secret" not in response.text


# ---------------- contradictions ----------------


def test_patch_idempotent_replay_returns_without_restamping() -> None:
    original = _contradiction(status=ContradictionStatus.CONFIRMADA)
    client = _client(_FakeSession([original]))
    response = client.patch("/contradictions/1", json={"status": "confirmada"})
    assert response.status_code == 200
    assert response.json()["status"] == "confirmada"
    assert response.json()["reviewed_by"] is None


def test_patch_concurrent_change_is_409() -> None:
    cas_result = _Res(None, rowcount=0)
    client = _client(_FakeSession([_contradiction(), cas_result]))
    response = client.patch("/contradictions/1", json={"status": "confirmada"})
    assert response.status_code == 409
    assert "concurrently" in response.json()["detail"]


def test_delete_contradiction_success() -> None:
    target = _contradiction()
    session = _FakeSession([target])
    client = _client(session)
    response = client.delete("/contradictions/1")
    assert response.status_code == 204
    assert session.deleted == [target]


# ---------------- diff ----------------


def test_diff_temporal_error_with_sqlalchemy_cause_is_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _boom(*_a: Any, **_k: Any) -> Any:
        raise TemporalError("analyzer wrapped db") from _op_error()

    monkeypatch.setattr(diff_module.TemporalAnalyzer, "diff_versions", _boom)
    client = _client(_FakeSession([_version(1, 1), _version(2, 2)]))
    response = client.get("/diff", params={"doc": 1, "from_version": 1, "to_version": 2})
    assert response.status_code == 503
    assert response.json()["detail"] == "diff backend unavailable"
    assert "db down" not in response.text


def test_diff_sqlalchemy_error_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom(*_a: Any, **_k: Any) -> Any:
        raise _op_error()

    monkeypatch.setattr(diff_module.TemporalAnalyzer, "diff_versions", _boom)
    client = _client(_FakeSession([_version(1, 1), _version(2, 2)]))
    response = client.get("/diff", params={"doc": 1, "from_version": 1, "to_version": 2})
    assert response.status_code == 503
    assert response.json()["detail"] == "diff backend unavailable"


# ---------------- documents ----------------


def test_create_document_integrity_error_is_409() -> None:
    integrity = IntegrityError("INSERT INTO documents", {}, Exception("dup"))
    client = _client(_FakeSession([None], flush_exc=integrity))
    response = client.post("/documents", json={"title": "Novo"})
    assert response.status_code == 409
    assert "already exists" in response.json()["detail"]


def _incoming_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str = "doc.md"
) -> tuple[Path, Any]:
    from palimpsesto.config import settings

    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)
    file = data_dir / settings.default_tenant / "incoming" / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("conteúdo", encoding="utf-8")
    return file, settings


def test_create_version_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file, _settings = _incoming_file(monkeypatch, tmp_path, "ok.md")

    async def _fake_ingest(_self: Any, **kwargs: Any) -> DocumentVersion:
        assert kwargs["file_path"] == file.resolve()
        return _version(9, kwargs["version_no"])

    monkeypatch.setattr(documents_module.IngestionPipeline, "ingest_document", _fake_ingest)
    client = _client(_FakeSession([_document(), None]))
    payload = {"version_no": 3, "valid_from": "2024-01-01", "file_path": str(file)}
    response = client.post("/documents/1/versions", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["id"] == 9
    assert response.json()["version_no"] == 3


def test_create_version_ingestion_sqlalchemy_cause_is_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file, _settings = _incoming_file(monkeypatch, tmp_path, "dbfail.md")

    async def _boom(*_a: Any, **_k: Any) -> Any:
        raise IngestionError("ingest wrapped db") from _op_error()

    monkeypatch.setattr(documents_module.IngestionPipeline, "ingest_document", _boom)
    client = _client(_FakeSession([_document(), None]))
    payload = {"version_no": 1, "valid_from": "2024-01-01", "file_path": str(file)}
    response = client.post("/documents/1/versions", json=payload)
    assert response.status_code == 503
    assert response.json()["detail"] == "ingestion backend unavailable"
    assert "db down" not in response.text


def test_resolve_ingest_path_unsafe_tenant_rejected(tmp_path: Path) -> None:
    for tenant_id in ("", "../victim", "a/b", "a..b", ".hidden"):
        with pytest.raises(HTTPException) as exc_info:
            documents_module._resolve_ingest_path(str(tmp_path / "x.md"), tmp_path, tenant_id)
        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == ("file_path must be within the tenant ingest directory")


def test_resolve_ingest_path_symlinked_tenant_dir_rejected(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    victim = tmp_path / "victim"
    incoming = victim / "incoming"
    incoming.mkdir(parents=True)
    file = incoming / "doc.md"
    file.write_text("conteúdo", encoding="utf-8")
    (data_dir).mkdir(parents=True, exist_ok=True)
    (data_dir / "tenant-a").symlink_to(victim, target_is_directory=True)

    with pytest.raises(HTTPException) as exc_info:
        documents_module._resolve_ingest_path(str(file), data_dir, "tenant-a")
    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "file_path must be within the tenant ingest directory"


# ---------------- supersedes ----------------


class _ScanAnalyzer:
    calls: list[int] = []

    def __init__(self, _db: Any) -> None:
        pass

    async def find_supersedes_candidates(
        self, document_id: int, min_similarity: float
    ) -> list[dict[str, Any]]:
        del min_similarity
        type(self).calls.append(document_id)
        return []


async def test_supersedes_scan_all_capped_at_100(monkeypatch: pytest.MonkeyPatch) -> None:
    _ScanAnalyzer.calls = []
    monkeypatch.setattr(supersedes_module, "TemporalAnalyzer", _ScanAnalyzer)
    response = await supersedes_module.get_supersedes_suggestions(
        document_id=None,
        min_similarity=0.5,
        db=_FakeSession([list(range(1, 101))]),  # type: ignore[arg-type]
    )
    assert response.total == 0
    assert len(_ScanAnalyzer.calls) == 100


async def test_supersedes_temporal_sqlalchemy_cause_is_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Boom:
        def __init__(self, _db: Any) -> None:
            pass

        async def find_supersedes_candidates(self, **_k: Any) -> Any:
            raise TemporalError("wrapped db") from _op_error()

    monkeypatch.setattr(supersedes_module, "TemporalAnalyzer", _Boom)
    with pytest.raises(HTTPException) as exc_info:
        await supersedes_module.get_supersedes_suggestions(
            document_id=1,
            min_similarity=0.5,
            db=_FakeSession([_document()]),  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "supersedes backend unavailable"


async def test_supersedes_sqlalchemy_error_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Boom:
        def __init__(self, _db: Any) -> None:
            pass

        async def find_supersedes_candidates(self, **_k: Any) -> Any:
            raise _op_error()

    monkeypatch.setattr(supersedes_module, "TemporalAnalyzer", _Boom)
    with pytest.raises(HTTPException) as exc_info:
        await supersedes_module.get_supersedes_suggestions(
            document_id=1,
            min_similarity=0.5,
            db=_FakeSession([_document()]),  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "supersedes backend unavailable"


# ---------------- schemas ----------------


def test_search_request_valid_known_as_of_passes() -> None:
    past = datetime(2025, 1, 1, tzinfo=UTC)
    request = SearchRequest(query="x", known_as_of=past)
    assert request.known_as_of == past
    # None means "now" downstream and always passes validation.
    assert SearchRequest(query="x", known_as_of=None).known_as_of is None
    assert SearchRequest(query="x").known_as_of is None


def test_search_request_future_known_as_of_rejected() -> None:
    future = datetime.now(UTC) + timedelta(days=1)
    with pytest.raises(ValidationError):
        SearchRequest(query="x", known_as_of=future)


def test_version_create_inverted_interval_rejected() -> None:
    with pytest.raises(ValidationError):
        VersionCreate(
            version_no=1,
            valid_from=date(2025, 1, 1),
            valid_to=date(2025, 1, 1),
            file_path="x.md",
        )
    with pytest.raises(ValidationError):
        VersionCreate(
            version_no=1,
            valid_from=date(2025, 1, 2),
            valid_to=date(2025, 1, 1),
            file_path="x.md",
        )


# ---------------- metrics ----------------


def test_render_multiple_summaries_skips_other_series() -> None:
    metrics_module.reset()
    try:
        metrics_module.observe("a_seconds", 0.1)
        metrics_module.observe("b_seconds", 0.2)
        metrics_module.inc("some_counter_total")
        text = metrics_module.render()
        assert "a_seconds_sum 0.1" in text
        assert "b_seconds_sum 0.2" in text
        assert "a_seconds_count 1" in text
        assert "b_seconds_count 1" in text
        assert "some_counter_total 1.0" in text
    finally:
        metrics_module.reset()


# ---------------- main lifespan / production import ----------------


class _ProbeSession:
    def __init__(self, exc: Exception | None = None) -> None:
        self.exc = exc

    async def execute(self, *_a: Any, **_k: Any) -> Any:
        if self.exc is not None:
            raise self.exc
        return object()


class _SessionCM:
    def __init__(self, session: Any) -> None:
        self.session = session

    async def __aenter__(self) -> Any:
        return self.session

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _FakeDatabaseHandle:
    def __init__(self, session: Any) -> None:
        self._session = session
        self.closed = False

    def session(self, *_a: Any, **_k: Any) -> _SessionCM:
        return _SessionCM(self._session)

    async def close(self) -> None:
        self.closed = True


def _patch_lifespan(monkeypatch: pytest.MonkeyPatch, handle: _FakeDatabaseHandle) -> dict[str, Any]:
    calls: dict[str, Any] = {"verified": [], "fail_fast": 0}
    monkeypatch.setattr(main_module, "db", handle)
    monkeypatch.setattr(main_module, "configure_tracing", lambda: None)
    monkeypatch.setattr("palimpsesto.log_config.configure_logging", lambda: None)

    async def _verify(session: Any) -> None:
        calls["verified"].append(session)

    monkeypatch.setattr(main_module, "verify_rls_binding", _verify)

    def _fail_fast() -> None:
        calls["fail_fast"] += 1

    monkeypatch.setattr("palimpsesto.api.auth.fail_fast_if_insecure_production", _fail_fast)
    return calls


async def test_lifespan_success_verifies_rls_when_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handle = _FakeDatabaseHandle(_ProbeSession())
    calls = _patch_lifespan(monkeypatch, handle)
    monkeypatch.setattr(main_module.settings, "require_rls", True)
    async with main_module.lifespan(main_module.app):
        assert calls["verified"]
        assert calls["fail_fast"] == 1
    assert handle.closed is True


async def test_lifespan_db_failure_raises_and_still_disposes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handle = _FakeDatabaseHandle(_ProbeSession(exc=RuntimeError("db unreachable")))
    calls = _patch_lifespan(monkeypatch, handle)
    monkeypatch.setattr(main_module.settings, "require_rls", True)
    with pytest.raises(RuntimeError, match="db unreachable"):
        async with main_module.lifespan(main_module.app):
            pass
    assert handle.closed is True
    assert calls["fail_fast"] == 0


def test_main_module_production_import_runs_fail_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    import palimpsesto.api.auth as auth_module

    calls: list[bool] = []
    monkeypatch.setattr(
        auth_module,
        "fail_fast_if_insecure_production",
        lambda: calls.append(True),
    )
    original_environment = main_module.settings.environment
    monkeypatch.setattr(main_module.settings, "environment", "production")
    try:
        importlib.reload(main_module)
        assert calls == [True]
        assert main_module._is_production is True
        assert main_module.app.docs_url is None
        assert main_module.app.openapi_url is None
    finally:
        main_module.settings.environment = original_environment
        importlib.reload(main_module)
    assert main_module._is_production is False


# ---------------- rbac (already covered; keep a direct sanity pin) ----------------


def test_required_role_none_path_and_head_normalization() -> None:
    from palimpsesto.api.rbac import Role, required_role

    assert required_role("GET", None) is None
    assert required_role("HEAD", "/documents") is Role.READER
    assert required_role("head", "/documents") is Role.READER
    assert required_role("GET", "/unregistered") is None

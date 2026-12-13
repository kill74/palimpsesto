"""Tests for POST /evidence (direct route calls) and the offline verifier."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from scripts import verify_evidence_pack as verifier_module
from scripts.verify_evidence_pack import verify_pack
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.auth import Role
from palimpsesto.api.rbac import required_role
from palimpsesto.api.routes import evidence as evidence_module
from palimpsesto.api.routes.evidence import create_evidence_pack
from palimpsesto.api.schemas import EvidenceRequest
from palimpsesto.config import settings
from palimpsesto.db.models import Chunk, Document, DocumentVersion, VersionStatus
from palimpsesto.ingest.hash import compute_file_hash

TEXT = "22 dias úteis de férias — texto completo."
CONTENT_HASH = "c" * 64
PAST_KNOWN = datetime(2025, 2, 1, tzinfo=UTC)


def _result(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "chunk_id": 1,
        "document_id": 5,
        "document_title": "Regulamento de Férias",
        "version_id": 10,
        "version_no": 2,
        "valid_from": date(2024, 1, 1),
        "valid_to": None,
        "section": "§1",
        "page": 2,
        "text": TEXT,
        "score": 0.9,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _version_row(version_id: int = 10) -> SimpleNamespace:
    return SimpleNamespace(id=version_id, content_hash=CONTENT_HASH, status=VersionStatus.VIGENTE)


class _FakeRetriever:
    def __init__(
        self,
        results: list[Any],
        *,
        hybrid_alpha: float | None = 0.5,
        embed_error: Exception | None = None,
        **constructor_kwargs: Any,
    ) -> None:
        self.results = results
        self.hybrid_alpha = 0.5 if hybrid_alpha is None else hybrid_alpha
        self.constructor_kwargs = constructor_kwargs
        self.embed_error = embed_error
        self.embed_calls = 0
        self.search_kwargs: dict[str, Any] = {}

    async def embed_query(self, _text: str) -> list[float]:
        self.embed_calls += 1
        if self.embed_error is not None:
            raise self.embed_error
        return [0.1, 0.2]

    async def search(self, **kwargs: Any) -> list[Any]:
        self.search_kwargs = kwargs
        return list(self.results)


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class _FakeDB:
    def __init__(self, versions: list[Any]) -> None:
        self.versions = versions
        self.commits = 0
        self.execute_calls = 0

    async def execute(self, *_args: Any, **_kwargs: Any) -> _FakeResult:
        self.execute_calls += 1
        return _FakeResult(self.versions)

    async def commit(self) -> None:
        self.commits += 1


def _patch_retriever(
    monkeypatch: pytest.MonkeyPatch,
    results: list[Any],
    *,
    embed_error: Exception | None = None,
) -> list[_FakeRetriever]:
    created: list[_FakeRetriever] = []

    def _factory(session: Any = None, **kwargs: Any) -> _FakeRetriever:
        retriever = _FakeRetriever(results, embed_error=embed_error, session=session, **kwargs)
        created.append(retriever)
        return retriever

    monkeypatch.setattr(evidence_module, "TemporalRetriever", _factory)
    return created


def _patch_rebind(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []

    async def _rebind(db: Any) -> None:
        calls.append(db)

    monkeypatch.setattr(evidence_module, "rebind_rls_tenant", _rebind)
    return calls


def _expected_pack_sha256(
    question: str, as_of: str, known_as_of: str | None, seal_sources: list[dict[str, Any]]
) -> str:
    payload = {
        "question": question,
        "as_of": as_of,
        "known_as_of": known_as_of,
        "sources": seal_sources,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_evidence_router_registered_as_reader() -> None:
    assert evidence_module.router.prefix == "/evidence"
    assert evidence_module.router.routes
    assert required_role("POST", "/evidence") == Role.READER


async def test_hybrid_path_commits_embeds_rebinds_and_seals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _patch_retriever(monkeypatch, [_result()])
    rebind_calls = _patch_rebind(monkeypatch)
    db = _FakeDB([_version_row()])
    request = EvidenceRequest(
        question="Quantos dias de férias?",
        as_of=date(2025, 3, 1),
        known_as_of=PAST_KNOWN,
        top_k=3,
        min_score=0.2,
        hybrid_alpha=0.7,
    )

    pack = await create_evidence_pack(request, db)  # type: ignore[arg-type]

    retriever = created[0]
    assert db.commits == 1
    assert rebind_calls == [db]
    assert retriever.embed_calls == 1
    assert retriever.hybrid_alpha == 0.7
    assert retriever.constructor_kwargs["top_k"] == 3
    assert retriever.constructor_kwargs["min_score"] == 0.2
    assert retriever.search_kwargs["query_embedding"] == [0.1, 0.2]
    assert retriever.search_kwargs["query_embedding_provided"] is True
    assert retriever.search_kwargs["hybrid_alpha"] == 0.7

    assert pack.as_of == date(2025, 3, 1)
    assert pack.known_as_of == PAST_KNOWN
    source = pack.sources[0]
    assert source.chunk_id == 1
    assert source.document_id == 5
    assert source.document_title == "Regulamento de Férias"
    assert source.version_id == 10
    assert source.version_no == 2
    assert source.status == "vigente"
    assert source.content_hash == CONTENT_HASH
    assert source.excerpt == TEXT
    assert source.chunk_sha256 == hashlib.sha256(TEXT.encode("utf-8")).hexdigest()
    assert pack.pack_sha256 == _expected_pack_sha256(
        "Quantos dias de férias?",
        "2025-03-01",
        PAST_KNOWN.isoformat(),
        [
            {
                "chunk_id": 1,
                "version_id": 10,
                "chunk_sha256": source.chunk_sha256,
                "content_hash": CONTENT_HASH,
            }
        ],
    )
    # The shared helper the verifier imports must agree byte-for-byte.
    assert pack.pack_sha256 == evidence_module.compute_pack_sha256(
        question=pack.question,
        as_of_iso=pack.as_of.isoformat(),
        known_as_of_iso=PAST_KNOWN.isoformat(),
        source_hashes=[
            {
                "chunk_id": source.chunk_id,
                "version_id": source.version_id,
                "chunk_sha256": source.chunk_sha256,
                "content_hash": source.content_hash,
            }
        ],
    )


async def test_bm25_path_skips_embedding_commit_and_rebind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _patch_retriever(monkeypatch, [_result()])
    rebind_calls = _patch_rebind(monkeypatch)
    db = _FakeDB([_version_row()])

    pack = await create_evidence_pack(
        EvidenceRequest(question="x", as_of=date(2025, 3, 1), hybrid_alpha=0.0),
        db,  # type: ignore[arg-type]
    )

    retriever = created[0]
    assert retriever.embed_calls == 0
    assert db.commits == 0
    assert rebind_calls == []
    assert "query_embedding" not in retriever.search_kwargs
    assert "query_embedding_provided" not in retriever.search_kwargs
    assert [s.chunk_id for s in pack.sources] == [1]


async def test_defaults_resolve_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "retrieval_top_k", 7)
    monkeypatch.setattr(settings, "retrieval_min_score", 0.11)
    monkeypatch.setattr(settings, "hybrid_alpha", 0.0)
    created = _patch_retriever(monkeypatch, [_result()])
    _patch_rebind(monkeypatch)
    db = _FakeDB([_version_row()])

    pack = await create_evidence_pack(EvidenceRequest(question="x"), db)  # type: ignore[arg-type]

    retriever = created[0]
    assert retriever.constructor_kwargs["top_k"] == 7
    assert retriever.constructor_kwargs["min_score"] == 0.11
    assert retriever.hybrid_alpha == 0.0
    assert retriever.search_kwargs["top_k"] == 7
    assert retriever.search_kwargs["min_score"] == 0.11
    assert retriever.search_kwargs["hybrid_alpha"] == 0.0
    assert pack.as_of == date.today()
    assert pack.known_as_of is None


async def test_missing_version_row_excludes_source(monkeypatch: pytest.MonkeyPatch) -> None:
    results = [_result(chunk_id=1, version_id=10), _result(chunk_id=2, version_id=99)]
    _patch_retriever(monkeypatch, results)
    db = _FakeDB([_version_row(10)])

    pack = await create_evidence_pack(
        EvidenceRequest(question="x", as_of=date(2025, 3, 1), hybrid_alpha=0.0),
        db,  # type: ignore[arg-type]
    )

    assert [s.chunk_id for s in pack.sources] == [1]
    only = pack.sources[0]
    assert pack.pack_sha256 == _expected_pack_sha256(
        "x",
        "2025-03-01",
        None,
        [
            {
                "chunk_id": only.chunk_id,
                "version_id": only.version_id,
                "chunk_sha256": only.chunk_sha256,
                "content_hash": CONTENT_HASH,
            }
        ],
    )


async def test_empty_results_seal_empty_pack_without_enrichment_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_retriever(monkeypatch, [])
    db = _FakeDB([])

    pack = await create_evidence_pack(
        EvidenceRequest(question="x", hybrid_alpha=0.0),
        db,  # type: ignore[arg-type]
    )

    assert pack.sources == []
    assert db.execute_calls == 0
    assert pack.pack_sha256 == _expected_pack_sha256("x", date.today().isoformat(), None, [])


async def test_embed_failure_propagates_after_rebind(monkeypatch: pytest.MonkeyPatch) -> None:
    created = _patch_retriever(monkeypatch, [_result()], embed_error=RuntimeError("ollama down"))
    rebind_calls = _patch_rebind(monkeypatch)
    db = _FakeDB([_version_row()])

    with pytest.raises(RuntimeError, match="ollama down"):
        await create_evidence_pack(
            EvidenceRequest(question="x", hybrid_alpha=0.5),
            db,  # type: ignore[arg-type]
        )

    assert db.commits == 1
    assert rebind_calls == [db]
    assert created[0].search_kwargs == {}


def test_known_as_of_naive_rejected_by_schema() -> None:
    with pytest.raises(ValidationError):
        EvidenceRequest(question="x", known_as_of=datetime(2025, 2, 1))  # noqa: DTZ001


def test_known_as_of_future_rejected_by_schema() -> None:
    with pytest.raises(ValidationError):
        EvidenceRequest(
            question="x",
            known_as_of=datetime.now(UTC) + timedelta(days=1),
        )


def test_evidence_request_bounds() -> None:
    for kwargs in (
        {"question": ""},
        {"question": "x" * 4001},
        {"question": "x", "top_k": 0},
        {"question": "x", "top_k": 101},
        {"question": "x", "min_score": 1.1},
        {"question": "x", "hybrid_alpha": -0.1},
    ):
        with pytest.raises(ValidationError):
            EvidenceRequest(**kwargs)


# ---------------------------------------------------------------------------
# Offline verifier (real SQLite session via the conftest ``session`` fixture)
# ---------------------------------------------------------------------------


def _seeded_pack_dict(
    *,
    chunk_id: int,
    version_id: int,
    chunk_text: str,
    content_hash: str,
    sealed_content_hash: str | None = None,
    pack_sha256: str | None = None,
) -> dict[str, Any]:
    sealed_hash = sealed_content_hash if sealed_content_hash is not None else content_hash
    chunk_sha256 = hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()
    seal_sources = [
        {
            "chunk_id": chunk_id,
            "version_id": version_id,
            "chunk_sha256": chunk_sha256,
            "content_hash": sealed_hash,
        }
    ]
    return {
        "question": "Quantos dias de férias?",
        "as_of": "2025-03-01",
        "known_as_of": None,
        "generated_at": "2025-03-01T00:00:00+00:00",
        "sources": [
            {
                "chunk_id": chunk_id,
                "document_id": 5,
                "document_title": "Regulamento de Férias",
                "version_id": version_id,
                "version_no": 1,
                "status": "vigente",
                "section": "§1",
                "page": 1,
                "valid_from": "2024-01-01",
                "valid_to": None,
                "content_hash": sealed_hash,
                "chunk_sha256": chunk_sha256,
                "excerpt": chunk_text,
                "score": 0.9,
            }
        ],
        "pack_sha256": pack_sha256
        if pack_sha256 is not None
        else _expected_pack_sha256("Quantos dias de férias?", "2025-03-01", None, seal_sources),
    }


async def _seed(session: AsyncSession, tmp_path: Path) -> SimpleNamespace:
    snapshot = tmp_path / "snapshot.txt"
    snapshot.write_bytes(b"conteudo-fonte")
    content_hash = compute_file_hash(snapshot)
    document = Document(title="Regulamento de Férias")
    session.add(document)
    await session.flush()
    version = DocumentVersion(
        document_id=document.id,
        version_no=1,
        content_hash=content_hash,
        valid_from=date(2024, 1, 1),
        valid_to=None,
        known_from=datetime(2024, 1, 1, tzinfo=UTC),
        status=VersionStatus.VIGENTE,
        raw_path=str(snapshot),
    )
    session.add(version)
    await session.flush()
    chunk = Chunk(
        version_id=version.id,
        section="§1",
        position=0,
        page=1,
        text=TEXT,
        text_source="native",
    )
    session.add(chunk)
    await session.flush()
    return SimpleNamespace(
        document=document,
        version=version,
        chunk=chunk,
        snapshot=snapshot,
        content_hash=content_hash,
        text=TEXT,
    )


def _pack_for(seeded: SimpleNamespace, **kwargs: Any) -> dict[str, Any]:
    return _seeded_pack_dict(
        chunk_id=int(seeded.chunk.id),
        version_id=int(seeded.version.id),
        chunk_text=seeded.text,
        content_hash=seeded.content_hash,
        **kwargs,
    )


async def test_verifier_all_pass_with_snapshot(session: AsyncSession, tmp_path: Path) -> None:
    seeded = await _seed(session, tmp_path)

    verdicts = await verify_pack(session, _pack_for(seeded))

    assert verdicts[0] == {
        "chunk_id": None,
        "status": "PASS",
        "detail": "pack_sha256 matches",
    }
    assert verdicts[1]["chunk_id"] == seeded.chunk.id
    assert verdicts[1]["status"] == "PASS"
    assert "snapshot verified" in verdicts[1]["detail"]


async def test_route_pack_verifies_end_to_end(
    session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = await _seed(session, tmp_path)
    result = _result(
        chunk_id=int(seeded.chunk.id),
        document_id=int(seeded.document.id),
        version_id=int(seeded.version.id),
        version_no=1,
        text=seeded.text,
    )
    _patch_retriever(monkeypatch, [result])

    pack = await create_evidence_pack(
        EvidenceRequest(
            question="Quantos dias de férias?",
            as_of=date(2025, 3, 1),
            hybrid_alpha=0.0,
        ),
        session,
    )
    verdicts = await verify_pack(session, pack.model_dump(mode="json"))

    assert [v["status"] for v in verdicts] == ["PASS", "PASS"]
    assert pack.sources[0].content_hash == seeded.content_hash


async def test_verifier_chunk_text_tampered_fails(session: AsyncSession, tmp_path: Path) -> None:
    seeded = await _seed(session, tmp_path)
    pack = _pack_for(seeded)
    seeded.chunk.text = "texto adulterado"
    await session.flush()

    verdicts = await verify_pack(session, pack)

    assert verdicts[0]["status"] == "PASS"
    assert verdicts[1]["status"] == "FAIL"
    assert "chunk_sha256" in verdicts[1]["detail"]


async def test_verifier_pack_sha_tampered_fails_pack_only(
    session: AsyncSession, tmp_path: Path
) -> None:
    seeded = await _seed(session, tmp_path)
    pack = _pack_for(seeded, pack_sha256="0" * 64)

    verdicts = await verify_pack(session, pack)

    assert verdicts[0]["chunk_id"] is None
    assert verdicts[0]["status"] == "FAIL"
    assert "pack_sha256" in verdicts[0]["detail"]
    assert verdicts[1]["status"] == "PASS"


async def test_verifier_content_hash_tampered_fails(session: AsyncSession, tmp_path: Path) -> None:
    seeded = await _seed(session, tmp_path)
    pack = _pack_for(seeded, sealed_content_hash="f" * 64)

    verdicts = await verify_pack(session, pack)

    assert verdicts[0]["status"] == "PASS"
    assert verdicts[1]["status"] == "FAIL"
    assert "content_hash" in verdicts[1]["detail"]


async def test_verifier_missing_chunk_fails(session: AsyncSession, tmp_path: Path) -> None:
    seeded = await _seed(session, tmp_path)
    pack = _seeded_pack_dict(
        chunk_id=999999,
        version_id=int(seeded.version.id),
        chunk_text=seeded.text,
        content_hash=seeded.content_hash,
    )

    verdicts = await verify_pack(session, pack)

    assert verdicts[1]["chunk_id"] == 999999
    assert verdicts[1]["status"] == "FAIL"
    assert verdicts[1]["detail"] == "chunk missing"


async def test_verifier_missing_version_fails(session: AsyncSession, tmp_path: Path) -> None:
    seeded = await _seed(session, tmp_path)
    pack = _seeded_pack_dict(
        chunk_id=int(seeded.chunk.id),
        version_id=999999,
        chunk_text=seeded.text,
        content_hash=seeded.content_hash,
    )

    verdicts = await verify_pack(session, pack)

    assert verdicts[1]["status"] == "FAIL"
    assert verdicts[1]["detail"] == "version missing"


async def test_verifier_snapshot_missing_skips(session: AsyncSession, tmp_path: Path) -> None:
    seeded = await _seed(session, tmp_path)
    pack = _pack_for(seeded)
    seeded.snapshot.unlink()

    verdicts = await verify_pack(session, pack)

    assert verdicts[0]["status"] == "PASS"
    assert verdicts[1]["status"] == "SKIP"
    assert verdicts[1]["detail"] == "snapshot missing"


async def test_verifier_no_snapshot_skips(session: AsyncSession, tmp_path: Path) -> None:
    seeded = await _seed(session, tmp_path)
    pack = _pack_for(seeded)
    seeded.version.raw_path = None
    await session.flush()

    verdicts = await verify_pack(session, pack)

    assert verdicts[1]["status"] == "SKIP"
    assert verdicts[1]["detail"] == "no snapshot"


async def test_verifier_snapshot_tampered_fails(session: AsyncSession, tmp_path: Path) -> None:
    seeded = await _seed(session, tmp_path)
    pack = _pack_for(seeded)
    seeded.snapshot.write_bytes(b"outro conteudo")

    verdicts = await verify_pack(session, pack)

    assert verdicts[1]["status"] == "FAIL"
    assert "snapshot" in verdicts[1]["detail"]


def test_verifier_cli_exit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pack_path = tmp_path / "pack.json"
    pack_path.write_text("{}", encoding="utf-8")

    async def _passing(_pack: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {"chunk_id": None, "status": "PASS", "detail": "pack_sha256 matches"},
            {"chunk_id": 1, "status": "SKIP", "detail": "no snapshot"},
        ]

    monkeypatch.setattr(verifier_module, "_verify_with_db", _passing)
    assert verifier_module.main([str(pack_path)]) == 0
    out = capsys.readouterr().out
    assert "summary: PASS=1 FAIL=0 SKIP=1" in out
    assert "pack_sha256 matches" in out

    async def _failing(_pack: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"chunk_id": 1, "status": "FAIL", "detail": "chunk missing"}]

    monkeypatch.setattr(verifier_module, "_verify_with_db", _failing)
    assert verifier_module.main([str(pack_path)]) == 1
    assert "summary: PASS=0 FAIL=1 SKIP=0" in capsys.readouterr().out

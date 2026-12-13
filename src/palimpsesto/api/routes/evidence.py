"""Evidence pack endpoint (``POST /evidence``, reader role).

Builds a self-contained, hash-sealed pack of the temporally filtered
chunks that answer a question, so the pack can later be checked offline
against the database (and any retained raw snapshot) by
``scripts/verify_evidence_pack.py`` without trusting the pack itself.

Canonical pack hash (the verifier recomputes exactly this)::

    payload = {
        "question": <question>,
        "as_of": <as_of.isoformat()>,
        "known_as_of": <known_as_of.isoformat() or None>,
        "sources": [
            {
                "chunk_id": <chunk_id>,
                "version_id": <version_id>,
                "chunk_sha256": <chunk_sha256>,
                "content_hash": <content_hash>,
            },
            ...
        ],
    }
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    pack_sha256 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

``sources`` appear in retrieval order (only the four fields above per
source participate; excerpts/scores are deliberately excluded so the
seal binds identity and content, not ranking). ``chunk_sha256`` is
``hashlib.sha256(result.text.encode("utf-8")).hexdigest()`` and
``excerpt`` is the full ``SearchResult.text``.

Schemas live in the central ``api.schemas`` module; the canonical
seal implementation (``compute_pack_sha256``) stays here beside the
route and is imported by the verifier script. Unlike ``POST /ask`` there is no
generation and no degradation: retriever/embedding failures propagate
to the application's generic sanitized 500 handler. This route must
never fabricate sources -- an exception yields no pack at all.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import EvidencePack, EvidenceRequest, EvidenceSource
from palimpsesto.config import settings
from palimpsesto.db.models import DocumentVersion
from palimpsesto.db.session import get_db, rebind_rls_tenant
from palimpsesto.retrieval.temporal import TemporalRetriever

router = APIRouter(prefix="/evidence", tags=["evidence"])


def compute_pack_sha256(
    *,
    question: str,
    as_of_iso: str,
    known_as_of_iso: str | None,
    source_hashes: list[dict[str, Any]],
) -> str:
    """Compute the canonical ``pack_sha256`` seal for a pack.

    The payload is exactly ``{"question": ..., "as_of": <iso date>,
    "known_as_of": <iso datetime or None>, "sources": [{"chunk_id": ...,
    "version_id": ..., "chunk_sha256": ..., "content_hash": ...}, ...]}``
    serialized with ``json.dumps(payload, sort_keys=True,
    separators=(",", ":"), ensure_ascii=False)``, UTF-8 encoded and
    SHA-256 hex digested. ``scripts/verify_evidence_pack.py`` recomputes
    this from the pack fields and must stay byte-identical with it.

    Args:
        question: The question the pack was generated for.
        as_of_iso: Effective ``as_of`` date as an ISO string.
        known_as_of_iso: Knowledge-time instant as an ISO string, or
            None for current belief.
        source_hashes: Per-source dicts carrying (at least) ``chunk_id``,
            ``version_id``, ``chunk_sha256`` and ``content_hash``, in
            pack order.

    Returns:
        Lowercase hex SHA-256 digest (64 characters).
    """
    payload: dict[str, Any] = {
        "question": question,
        "as_of": as_of_iso,
        "known_as_of": known_as_of_iso,
        "sources": source_hashes,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@router.post("", response_model=EvidencePack)
async def create_evidence_pack(
    request: EvidenceRequest,
    db: AsyncSession = Depends(get_db),
) -> EvidencePack:
    """Build a hash-sealed evidence pack for one question.

    Retrieval mirrors ``POST /ask``/``GET /search``: a
    ``TemporalRetriever`` on the tenant-scoped session with
    ``top_k``/``min_score``/``hybrid_alpha`` resolved from the request
    or, when None, from settings. Non-BM25 modes commit the empty
    transaction, embed the question, rebind the transaction-local RLS
    GUC, and search with the precomputed embedding; ``hybrid_alpha=0``
    searches directly. ``as_of`` defaults to today and the retriever's
    ``min_score`` filter already applied ``min_score`` in SQL/Python.

    Args:
        request: Question (1..4000 chars), optional ``as_of`` /
            ``known_as_of`` bounds and optional retrieval knobs.
        db: Tenant-scoped session used for retrieval and enrichment.

    Returns:
        An ``EvidencePack`` whose sources carry the full chunk text,
        its SHA-256, and the source version's ``content_hash``/``status``,
        sealed by ``pack_sha256`` (see module docstring). Sources whose
        version row no longer exists are excluded (defensive: retrieval
        only returns believed-valid versions, so a missing row means the
        corpus changed mid-request and the citation cannot be sealed).

    Notes:
        Any retriever/embedding/database failure propagates to the
        application's generic sanitized error handler (500); no sources
        are ever fabricated on failure.
    """
    as_of = request.as_of or date.today()
    top_k = request.top_k if request.top_k is not None else settings.retrieval_top_k
    min_score = request.min_score if request.min_score is not None else settings.retrieval_min_score
    hybrid_alpha = (
        request.hybrid_alpha if request.hybrid_alpha is not None else settings.hybrid_alpha
    )

    retriever = TemporalRetriever(
        session=db,
        top_k=top_k,
        min_score=min_score,
        hybrid_alpha=hybrid_alpha,
    )
    if retriever.hybrid_alpha != 0:
        # Embedding HTTP wait must not pin the pooled connection:
        # commit the (still empty) transaction to release it, embed,
        # then rebind the transaction-local RLS GUC before retrieval
        # SQL runs (same pattern as routes/ask.py and routes/search.py).
        await db.commit()
        try:
            query_embedding = await retriever.embed_query(request.question)
        finally:
            await rebind_rls_tenant(db)
        results = await retriever.search(
            query=request.question,
            as_of=as_of,
            top_k=top_k,
            min_score=min_score,
            hybrid_alpha=hybrid_alpha,
            known_as_of=request.known_as_of,
            query_embedding=query_embedding,
            query_embedding_provided=True,
        )
    else:
        results = await retriever.search(
            query=request.question,
            as_of=as_of,
            top_k=top_k,
            min_score=min_score,
            hybrid_alpha=hybrid_alpha,
            known_as_of=request.known_as_of,
        )

    version_ids = list(dict.fromkeys(result.version_id for result in results))
    version_map: dict[int, DocumentVersion] = {}
    if version_ids:
        version_result = await db.execute(
            select(DocumentVersion).where(DocumentVersion.id.in_(version_ids))
        )
        version_map = {version.id: version for version in version_result.scalars().all()}

    sources: list[EvidenceSource] = []
    for result in results:
        version = version_map.get(result.version_id)
        if version is None:
            continue
        sources.append(
            EvidenceSource(
                chunk_id=result.chunk_id,
                document_id=result.document_id,
                document_title=result.document_title,
                version_id=result.version_id,
                version_no=result.version_no,
                status=version.status.value,
                section=result.section,
                page=result.page,
                valid_from=result.valid_from,
                valid_to=result.valid_to,
                content_hash=version.content_hash,
                chunk_sha256=hashlib.sha256(result.text.encode("utf-8")).hexdigest(),
                excerpt=result.text,
                score=result.score,
            )
        )

    pack_sha256 = compute_pack_sha256(
        question=request.question,
        as_of_iso=as_of.isoformat(),
        known_as_of_iso=(
            request.known_as_of.isoformat() if request.known_as_of is not None else None
        ),
        source_hashes=[
            {
                "chunk_id": source.chunk_id,
                "version_id": source.version_id,
                "chunk_sha256": source.chunk_sha256,
                "content_hash": source.content_hash,
            }
            for source in sources
        ],
    )
    return EvidencePack(
        question=request.question,
        as_of=as_of,
        known_as_of=request.known_as_of,
        generated_at=datetime.now(UTC),
        sources=sources,
        pack_sha256=pack_sha256,
    )

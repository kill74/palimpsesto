"""Question answering with grounded sources (``POST /ask``, reader role).

Pipeline: retrieve the top-10 temporally filtered chunks for the
question, generate an answer with the local LLM strictly from those
excerpts (``SYSTEM_PROMPT``), and attach citations plus warnings.

Error semantics differ from sibling routes, deliberately: this
endpoint never returns a 5xx for retrieval/LLM/internal failures.
Instead it returns HTTP 200 with ``confidence="no_evidence"``, a
sanitized ``error`` warning, and *no* exception text (details go to
server logs only -- returning them would leak internals). Clients
must therefore branch on ``confidence``/``warnings``. An LLM outage
alone is softer still: the answer falls back to the top excerpt.
Contradiction warnings are best-effort and can never fail the answer.
"""

from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.schemas import (
    AskRequest,
    AskResponse,
    SourceResponse,
    WarningResponse,
)
from palimpsesto.db.session import get_db
from palimpsesto.llm.client import LLMError, OllamaClient
from palimpsesto.retrieval.temporal import TemporalRetriever

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ask", tags=["ask"])

# Grounding contract for the LLM: answer only from the supplied
# excerpts, cite document/version/section/validity, flag contradictions,
# or admit insufficient evidence. Kept in PT-PT to match the corpus.
SYSTEM_PROMPT = """Você é um assistente de conhecimento que responde perguntas sobre documentos versionados.

Regras importantes:
1. Responde APENAS com base nos excertos fornecidos como contexto.
2. Se não houver evidência suficiente nos excertos, indica "Não tenho evidência suficiente para responder."
3. SEMPRE cita a fonte: nome do documento, versão, secção e data de vigência.
4. Se houver possíveis contradições entre as fontes, avisa o utilizador.
5. Responde em português europeu (PT-PT).
6. Não inventes informação que não esteja nos excertos.

Formato de resposta esperado:
- Resposta direta e concisa
- Fonte: [Documento], versão [X], secção [Y], em vigor desde [data]
- Aviso (se aplicável): possível contradição com [outra fonte]
"""


@router.post("", response_model=AskResponse)
async def ask(
    request: AskRequest,
    db: AsyncSession = Depends(get_db),
) -> AskResponse:
    """Answer a question from temporally filtered, tenant-scoped chunks.

    Args:
        request: Question (1..4000 chars), optional valid-time
            ``as_of`` (default today), optional ``confidence_threshold``
            used as the retrieval ``min_score`` floor (default 0.3),
            and optional ``known_as_of`` knowledge-time bound.
        db: Tenant-scoped session used for retrieval and warnings.

    Returns:
        Always HTTP 200 with an ``AskResponse``: a grounded answer with
        citations and ``confidence`` derived from the top retrieval
        score (>=0.7 ``high``, >=0.3 ``low``, else ``no_evidence`` --
        these label thresholds are fixed, independent of the requested
        ``confidence_threshold``), or a sanitized ``no_evidence``
        fallback (see module docstring) when retrieval finds nothing
        or anything fails internally. ``metadata`` carries
        ``num_results``/``top_score``, or the fixed ``internal_error``
        marker on failure.

    Notes:
        LLM failures (``LLMError``) degrade to returning the top
        excerpt verbatim; only the outer catch-all produces the
        ``error`` warning. Validation failures (422) and auth
        failures (401/403) happen before this body and are not
        converted into 200s.
    """
    as_of = request.as_of or date.today()
    confidence_threshold = (
        request.confidence_threshold if request.confidence_threshold is not None else 0.3
    )

    try:
        retriever = TemporalRetriever(session=db)
        if retriever.hybrid_alpha != 0:
            # Embedding HTTP wait must not pin the pooled connection:
            # commit the (still empty) transaction to release it,
            # embed, then rebind the transaction-local RLS GUC before
            # retrieval SQL runs (same pattern as the pre-generation
            # release below).
            await db.commit()
            from palimpsesto.db.session import rebind_rls_tenant

            try:
                query_embedding = await retriever.embed_query(request.question)
            finally:
                await rebind_rls_tenant(db)
            results = await retriever.search(
                query=request.question,
                as_of=as_of,
                top_k=10,
                min_score=confidence_threshold,
                known_as_of=request.known_as_of,
                query_embedding=query_embedding,
                query_embedding_provided=True,
            )
        else:
            results = await retriever.search(
                query=request.question,
                as_of=as_of,
                top_k=10,
                min_score=confidence_threshold,
                known_as_of=request.known_as_of,
            )

        if not results:
            return AskResponse(
                answer="Não tenho evidência suficiente para responder.",
                as_of=as_of,
                confidence="no_evidence",
                sources=[],
                warnings=[],
                metadata={"num_results": 0},
            )

        context = []
        sources = []
        for result in results:
            context_text = (
                f"Documento: {result.document_title}, "
                f"Versão: {result.version_no}, "
                f"Secção: {result.section or 'N/A'}, "
                f"Vigência: {result.valid_from} a {result.valid_to or 'presente'}, "
                f"Texto: {result.text}"
            )
            context.append(context_text)

            sources.append(
                SourceResponse(
                    document=result.document_title,
                    version=result.version_no,
                    section=result.section,
                    page=result.page,
                    valid_from=result.valid_from,
                    valid_to=result.valid_to,
                    excerpt=result.text[:500] + "..." if len(result.text) > 500 else result.text,
                )
            )

        # End the transaction before the long LLM call: retrieval is
        # done (results are plain dataclasses) and holding the pooled
        # connection through generation (120s x retries) lets ~30
        # concurrent /ask calls pin the whole pool. The commit also
        # ends the transaction-local RLS GUC, so rebind it for the
        # contradiction warning lookup below.
        await db.commit()
        from palimpsesto.db.session import rebind_rls_tenant

        await rebind_rls_tenant(db)

        try:
            llm_client = OllamaClient()
            llm_response = await llm_client.generate(
                prompt=request.question,
                system=SYSTEM_PROMPT,
                context=context,
            )
            answer = llm_response.text
        except LLMError as e:
            logger.warning(f"LLM generation failed: {e}")
            # Degrade to the top excerpt rather than failing the answer.
            answer = f"Baseado na evidência disponível:\n\n{results[0].text}"

        top_score = results[0].score if results else 0.0
        if top_score >= 0.7:
            confidence = "high"
        elif top_score >= 0.3:
            confidence = "low"
        else:
            confidence = "no_evidence"

        warnings = []
        # Heuristic only: sources spanning multiple versions may disagree.
        # Authoritative contradiction warnings come from the table below.
        version_numbers = {r.version_no for r in results}
        if len(version_numbers) > 1:
            warnings.append(
                WarningResponse(
                    type="multiple_versions",
                    message=f"Múltiplas versões encontradas: {sorted(version_numbers)}",
                )
            )

        used_chunk_ids = [r.chunk_id for r in results]
        contra_warnings = await _contradiction_warnings(db, used_chunk_ids)
        warnings.extend(contra_warnings)

        return AskResponse(
            answer=answer,
            as_of=as_of,
            confidence=confidence,
            sources=sources,
            warnings=warnings,
            metadata={
                "num_results": len(results),
                "top_score": top_score,
            },
        )

    except Exception:
        # Log the details server-side; never return internal exception text
        # to the client (information disclosure). Roll back first: if the
        # failure poisoned the transaction (dead connection), get_db's
        # commit would otherwise raise out of the dependency and turn
        # this degraded 200 into a 500.
        logger.exception("Ask failed")
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - best-effort; degraded reply still returns
            logger.debug("Rollback after ask failure failed", exc_info=True)
        return AskResponse(
            answer="Erro interno ao processar a pergunta.",
            as_of=as_of,
            confidence="no_evidence",
            sources=[],
            warnings=[WarningResponse(type="error", message="internal_error")],
            metadata={"error": "internal_error"},
        )


async def _contradiction_warnings(db: AsyncSession, chunk_ids: list[int]) -> list[WarningResponse]:
    """Build warnings for open contradictions touching the used chunks.

    Args:
        db: Tenant-scoped session (contradictions are tenant-filtered
            by the session layer, same as retrieval).
        chunk_ids: Chunks cited in the answer; empty short-circuits.

    Returns:
        One ``possible_contradiction`` warning per ``pendente``/
        ``confirmada`` contradiction involving any cited chunk (either
        side), or an empty list when there are none -- or when the
        check itself fails: this lookup is advisory, runs under a
        SAVEPOINT so its failure cannot poison the request session,
        and swallows all exceptions (logged) rather than failing an
        otherwise valid answer.
    """
    if not chunk_ids:
        return []
    from sqlalchemy import or_, select

    from palimpsesto.db.models import Contradiction, ContradictionStatus

    try:
        # SAVEPOINT: a failed SELECT rolls back only this check. Without it
        # the session is poisoned and the failure resurfaces at commit,
        # turning this graceful fallback into an unhandled 500.
        async with db.begin_nested():
            result = await db.execute(
                select(Contradiction).where(
                    or_(
                        Contradiction.chunk_a_id.in_(chunk_ids),
                        Contradiction.chunk_b_id.in_(chunk_ids),
                    ),
                    Contradiction.status.in_(
                        [ContradictionStatus.PENDENTE, ContradictionStatus.CONFIRMADA]
                    ),
                )
            )
            rows = result.scalars().all()
    except Exception:  # noqa: BLE001 - never break /ask on contradiction check
        logger.exception("Contradiction warning check failed; answering without warnings")
        return []
    return [
        WarningResponse(
            type="possible_contradiction",
            message=f"Possível contradição ({c.status.value}) em contradiction_id={c.id}",
            contradiction_id=c.id,
        )
        for c in rows
    ]

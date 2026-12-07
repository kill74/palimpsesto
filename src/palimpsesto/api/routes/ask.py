"""Ask routes - question answering with sources."""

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

# System prompt for the LLM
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
    """Answer a question with sources and temporal filtering."""
    as_of = request.as_of or date.today()
    confidence_threshold = (
        request.confidence_threshold if request.confidence_threshold is not None else 0.3
    )

    try:
        # Retrieve relevant chunks
        retriever = TemporalRetriever(session=db)
        results = await retriever.search(
            query=request.question,
            as_of=as_of,
            top_k=10,
            min_score=confidence_threshold,
            known_as_of=request.known_as_of,
        )

        # If no relevant results, return no_evidence
        if not results:
            return AskResponse(
                answer="Não tenho evidência suficiente para responder.",
                as_of=as_of,
                confidence="no_evidence",
                sources=[],
                warnings=[],
                metadata={"num_results": 0},
            )

        # Prepare context for LLM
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

        # Generate answer using LLM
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
            # Fallback: return first relevant excerpt
            answer = f"Baseado na evidência disponível:\n\n{results[0].text}"

        # Determine confidence based on top result score
        top_score = results[0].score if results else 0.0
        if top_score >= 0.7:
            confidence = "high"
        elif top_score >= 0.3:
            confidence = "low"
        else:
            confidence = "no_evidence"

        # Check for potential contradictions
        warnings = []
        # In a full implementation, this would check for contradictions
        # For now, we'll check if there are multiple sources with different versions
        version_numbers = {r.version_no for r in results}
        if len(version_numbers) > 1:
            warnings.append(
                WarningResponse(
                    type="multiple_versions",
                    message=f"Múltiplas versões encontradas: {sorted(version_numbers)}",
                )
            )

        # Phase 3: warn if used chunks participate in pendente/confirmada contradictions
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
        # to the client (information disclosure).
        logger.exception("Ask failed")
        return AskResponse(
            answer="Erro interno ao processar a pergunta.",
            as_of=as_of,
            confidence="no_evidence",
            sources=[],
            warnings=[WarningResponse(type="error", message="internal_error")],
            metadata={"error": "internal_error"},
        )


async def _contradiction_warnings(db: AsyncSession, chunk_ids: list[int]) -> list[WarningResponse]:
    """Warnings for pendente/confirmada contradictions on used chunks."""
    if not chunk_ids:
        return []
    from sqlalchemy import or_, select

    from palimpsesto.db.models import Contradiction, ContradictionStatus

    try:
        result = await db.execute(
            select(Contradiction).where(
                or_(
                    Contradiction.chunk_a_id.in_(chunk_ids), Contradiction.chunk_b_id.in_(chunk_ids)
                ),
                Contradiction.status.in_(
                    [ContradictionStatus.PENDENTE, ContradictionStatus.CONFIRMADA]
                ),
            )
        )
        rows = result.scalars().all()
    except Exception:  # noqa: BLE001 - never break /ask on contradiction check
        return []
    return [
        WarningResponse(
            type="possible_contradiction",
            message=f"Possível contradição ({c.status.value}) em contradiction_id={c.id}",
            contradiction_id=c.id,
        )
        for c in rows
    ]

"""Phase-3 contradiction service: scan candidates -> detect -> persist.

B3: NLI inference in BATCHES (`predict_batch`); the symmetric cache key is
(sha256(a), sha256(b), model, mode, threshold, similarity) so a result is
never reused across different detection settings; records
`n_pairs_evaluated`, `n_pairs_cached`, `time_total_ms`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.contradictions.candidates import CandidatePair, find_candidates
from palimpsesto.contradictions.detection import (
    DEFAULT_DETECTION_MODE,
    ContradictionResult,
    DetectionMode,
    rule_numeric_conflict,
)
from palimpsesto.db.models import Contradiction, ContradictionStatus
from palimpsesto.llm.nli import UNAVAILABLE, NLIClassifier

logger = logging.getLogger(__name__)


class NLIUnavailableError(Exception):
    """NLI backend not available."""


def _h(text: str) -> str:
    """Stable hash of a text for symmetric contradiction caching."""
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


@dataclass
class ScanResult:
    """Output of a contradiction scan."""

    n_pairs_evaluated: int = 0
    n_pairs_cached: int = 0
    n_pairs_considered: int = 0
    n_contradictions: int = 0
    time_total_ms: float = 0.0
    mode: str = DEFAULT_DETECTION_MODE
    nli_status: str = "ok"
    error: bool = False
    error_message: str | None = None
    results: list[ContradictionResult] = field(default_factory=list)
    persisted_ids: list[int] = field(default_factory=list)


class _SimpleCache:
    """Symmetric-pair cache keyed by text hashes + every result-affecting input."""

    def __init__(self) -> None:
        """Create an empty contradiction-result cache."""
        self.store: dict[tuple[str, str, str, str, float, float], ContradictionResult] = {}

    def key(
        self, a: str, b: str, model: str, mode: str, threshold: float, similarity: float | None
    ) -> tuple[str, str, str, str, float, float]:
        """Order-insensitive key including mode, threshold and similarity.

        The cached result encodes `mode`, the `threshold`-dependent decision and
        the `similarity`-dependent numeric rule, so all three must be part of
        the key (otherwise a later call with different settings reuses a stale
        result).
        """
        ha, hb = _h(a), _h(b)
        lo, hi = sorted((ha, hb))
        sim_key = -1.0 if similarity is None else round(float(similarity), 4)
        return (lo, hi, model, mode, round(float(threshold), 4), sim_key)


class ContradictionService:
    """Generate + classify + persist contradictions."""

    def __init__(self, session: AsyncSession, nli: NLIClassifier | None = None) -> None:
        """Store the session and NLI classifier (defaults to `build_nli_classifier`)."""
        self.session = session
        self.nli = nli
        self._nli_cache: dict[tuple[str, str, str, str, float, float], ContradictionResult] = {}
        self._cache_maxsize = 4096

    async def scan(
        self,
        as_of: date | None = None,
        mode: DetectionMode = DEFAULT_DETECTION_MODE,
        threshold: float | None = None,
        min_similarity: float = 0.4,
        max_pairs: int = 1000,
        persist: bool = True,
    ) -> ScanResult:
        """Scan `as_of`, detect contradictions, persist (non-destructive)."""
        t0 = time.perf_counter()
        as_of = as_of or date.today()
        result = ScanResult(mode=mode)
        if threshold is None:
            from palimpsesto.config import settings

            threshold = settings.contradiction_threshold

        cand = await find_candidates(
            self.session, as_of=as_of, min_similarity=min_similarity, max_pairs=max_pairs
        )
        result.n_pairs_considered = cand.n_pairs_returned

        if not cand.pairs:
            result.time_total_ms = (time.perf_counter() - t0) * 1000.0
            return result

        # ---- B3 batching: single predict_batch for A->B + B->A ----
        model = getattr(self.nli, "model", "nli")
        cache = _SimpleCache()

        nli_pairs_to_eval: list[tuple[str, str]] = []
        pair_meta: list[tuple[CandidatePair, float | None]] = []

        # rules_only doesn't need NLI
        needs_nli = mode != "rules_only"

        if needs_nli and self.nli is None:
            result.error = True
            result.nli_status = UNAVAILABLE
            result.error_message = (
                "NLI classifier unavailable (nli_status=unavailable); cannot classify."
            )
            result.time_total_ms = (time.perf_counter() - t0) * 1000.0
            return result

        for pair in cand.pairs:
            ta = pair.chunk_a.text
            tb = pair.chunk_b.text
            sim = pair.similarity
            pair_meta.append((pair, sim))
            if needs_nli:
                key = cache.key(ta, tb, model, mode, threshold, sim)
                if key in self._nli_cache or key in cache.store:
                    result.n_pairs_cached += 1
                    continue
                nli_pairs_to_eval.append((ta, tb))
                nli_pairs_to_eval.append((tb, ta))

        batch_results: list[Any] = []
        if needs_nli and nli_pairs_to_eval:
            if self.nli is None:  # narrowed by `needs_nli` check above; explicit for -O
                raise NLIUnavailableError("NLI classifier unavailable")
            batch_results = await self.nli.predict_batch(nli_pairs_to_eval)
            result.n_pairs_evaluated += len(nli_pairs_to_eval)
            # check NLI availability
            if mode != "rules_only" and any(
                getattr(r, "nli_status", "ok") != "ok" for r in batch_results
            ):
                # NLI unavailable in nli_only/hybrid = EXPLICIT ERROR, never 0
                result.error = True
                result.nli_status = UNAVAILABLE
                result.error_message = "NLI unavailable for some pairs (nli_status=unavailable)."
                # in rules_only we wouldn't be here
        # process pairs in order
        bi = 0
        for pair, sim in pair_meta:
            ta, tb = pair.chunk_a.text, pair.chunk_b.text
            key = cache.key(ta, tb, model, mode, threshold, sim)

            if not needs_nli:
                contra = rule_numeric_conflict(ta, tb, sim)
                res = ContradictionResult(
                    is_contradiction=contra,
                    score=1.0 if contra else 0.0,
                    mode="rules_only",
                    rule_conflict=contra,
                    signals=["numeric_conflict"] if contra else [],
                    nli_status="ok",
                )
            elif key in cache.store or key in self._nli_cache:
                res = cache.store.get(key) or self._nli_cache.get(key)  # type: ignore[assignment]
            else:
                # consume two batch results (A->B, B->A)
                ab = batch_results[bi]
                ba = batch_results[bi + 1]
                bi += 2
                nli_ok = (
                    getattr(ab, "nli_status", "ok") == "ok"
                    and getattr(ba, "nli_status", "ok") == "ok"
                )
                if not nli_ok:
                    res = ContradictionResult(
                        is_contradiction=False,
                        score=0.0,
                        mode=mode,
                        nli_status=UNAVAILABLE,
                        error=True,
                        error_message="NLI unavailable",
                        signals=["nli_unavailable"],
                    )
                else:
                    contra_ab = ab.score if ab.label == "contradiction" else 0.0
                    contra_ba = ba.score if ba.label == "contradiction" else 0.0
                    nli_max = max(contra_ab, contra_ba)
                    nli_contradiction = nli_max >= threshold
                    rule_conflict = rule_numeric_conflict(ta, tb, sim)
                    signals = []
                    if nli_contradiction:
                        signals.append("nli_contradiction")
                    if contra_ab > 0 and contra_ba > 0:
                        signals.append("nli_symmetric")
                    if rule_conflict:
                        signals.append("numeric_conflict")
                    if mode == "nli_only":
                        is_c = nli_contradiction
                        score = nli_max
                        fmode = "nli_only"
                    else:
                        is_c = nli_contradiction or rule_conflict
                        score = max(nli_max, 1.0 if rule_conflict else 0.0)
                        fmode = "hybrid"
                    res = ContradictionResult(
                        is_contradiction=is_c,
                        score=score,
                        mode=fmode,
                        nli_ab=ab.label,
                        nli_ba=ba.label,
                        nli_score_ab=ab.score,
                        nli_score_ba=ba.score,
                        nli_status="ok",
                        rule_conflict=rule_conflict,
                        signals=signals,
                    )
                cache.store[key] = res
                if len(self._nli_cache) >= self._cache_maxsize:
                    self._nli_cache.pop(next(iter(self._nli_cache)))
                self._nli_cache[key] = res

            result.results.append(res)
            if res.is_contradiction:
                result.n_contradictions += 1
                if persist:
                    cid = await self._persist(pair, res, as_of)
                    if cid is not None:
                        result.persisted_ids.append(cid)

        result.time_total_ms = (time.perf_counter() - t0) * 1000.0
        return result

    async def _persist(
        self, pair: CandidatePair, res: ContradictionResult, as_of: date | None
    ) -> int | None:
        """Persist a contradiction (status pendente)."""
        try:
            contradiction = Contradiction(
                chunk_a_id=pair.chunk_a.chunk_id,
                chunk_b_id=pair.chunk_b.chunk_id,
                nli_score=res.score,
                nli_label=res.nli_ab,
                status=ContradictionStatus.PENDENTE,
                nli_status=res.nli_status,
                mode=res.mode,
                nli_score_ab=res.nli_score_ab,
                nli_score_ba=res.nli_score_ba,
                as_of=as_of,
                signals=json.dumps(res.signals, ensure_ascii=False),
            )
            self.session.add(contradiction)
            await self.session.flush()
            return contradiction.id
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to persist contradiction: %s", e)
            return None


__all__ = ["ContradictionService", "ScanResult"]

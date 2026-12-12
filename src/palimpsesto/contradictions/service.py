"""Phase-3 contradiction service: scan candidates -> detect -> persist.

Batching (B3): all uncached pairs of a scan go through ONE
`predict_batch` call with both directions interleaved
(A->B, B->A, A->B, ...), so the processing loop consumes results
positionally — two per unique pair, in enqueue order.

Cache rationale: contradiction is symmetric, so the cache key sorts
the two text hashes — (A, B) and (B, A) hit the same entry. But the
stored decision also depends on the model, the detection mode, the
threshold, and the similarity-gated numeric rule, so ALL of them are
key components (threshold/similarity rounded to 4dp, `None`
similarity as -1.0): a cached result is never reused under different
settings. Two layers exist: a per-scan store plus the service-level
bounded cache (4096 entries, oldest-inserted eviction). A scan also
tracks `pending_keys` for duplicates *within* the scan, because the
per-scan store is only populated during processing — without it a
repeated pair would be enqueued twice and every later pair would
consume the wrong positional batch results.

Counting semantics (see `ScanResult`): `n_pairs_evaluated` counts
directional NLI calls (2 per unique uncached pair); `n_pairs_cached`
counts pairs served from either cache layer or deduped within the
scan; `n_pairs_considered` is the candidate count actually looped.

Persistence: contradictions are written as `pendente` inside a
savepoint (a failed row never poisons the scan transaction), and an
already-open row for the same unordered chunk pair + mode is reused
instead of duplicated across scans (see `_persist`).
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import and_, or_, select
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
    """Raised when an NLI-classification path runs without a classifier.

    Currently a defensive guard on the narrowed batch path in `scan`
    (the public unavailable case is reported on `ScanResult` instead
    of raised).
    """


def _h(text: str) -> str:
    """SHA-256 of the stripped text — the text component of the cache key.

    Args:
        text: Chunk text (surrounding whitespace ignored, so trivially
            re-wrapped copies of a chunk share cache entries).

    Returns:
        64-character lowercase hex digest.
    """
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


@dataclass
class ScanResult:
    """Output of one contradiction scan.

    `n_pairs_evaluated` counts directional NLI calls (2 per unique
    uncached pair), `n_pairs_cached` pairs served from cache or
    deduped within the scan, `n_pairs_considered` the candidate pairs
    looped (post candidate-generation caps), and `n_contradictions`
    the positive verdicts. When `error` is set (NLI unavailable),
    positives already found from available results still count — the
    flag means "classification was incomplete", never "no
    contradictions". `persisted_ids` lists contradiction rows created
    or reused (deduplicated, in scan order).
    """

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
    """Per-scan directional-pair cache (the service keeps its own bounded layer).

    Keys are built by `key()` below; storing is plain dict assignment
    by the scan loop, which is why within-scan duplicates need the
    separate `pending_keys` set in `ContradictionService.scan`.
    """

    def __init__(self) -> None:
        """Create an empty per-scan contradiction-result cache."""
        self.store: dict[tuple[str, str, str, str, float, float], ContradictionResult] = {}

    def key(
        self, a: str, b: str, model: str, mode: str, threshold: float, similarity: float | None
    ) -> tuple[str, str, str, str, float, float]:
        """Ordered key including mode, threshold and similarity.

        The cached result encodes `mode`, the `threshold`-dependent decision and
        the `similarity`-dependent numeric rule, so all three must be part of
        the key (otherwise a later call with different settings reuses a stale
        result). The key is DIRECTIONAL (a before b): a symmetric key would
        serve cached `nli_ab`/`nli_ba` transposed to a reversed pair.
        """
        ha, hb = _h(a), _h(b)
        # Exact floats, never rounded: rounding to 4dp makes distinct
        # settings collide (e.g. threshold 0.50004 vs 0.5) and serves a
        # verdict computed under the wrong threshold/similarity.
        sim_key = -1.0 if similarity is None else float(similarity)
        return (ha, hb, model, mode, float(threshold), sim_key)


class ContradictionService:
    """Generate candidates, classify them (batched, cached), persist positives.

    Owns the cross-scan result cache (`_nli_cache`, bounded at 4096
    entries with oldest-inserted eviction); all other state is
    per-scan local to `scan`.
    """

    def __init__(self, session: AsyncSession, nli: NLIClassifier | None = None) -> None:
        """Store the session and NLI classifier.

        Args:
            session: Async session used for candidate loading and
                persistence (its tenant scope applies throughout).
            nli: NLI classifier for inference. Unlike
                `TemporalAnalyzer`, NO default is built here: `None`
                makes NLI modes report an explicit unavailable error
                on the `ScanResult` (`rules_only` never needs it).
        """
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
        known_at: datetime | None = None,
    ) -> ScanResult:
        """Scan valid chunks at `as_of`, detect contradictions, persist hits.

        Enqueues each uncached candidate once (both NLI directions,
        deduplicated within the scan via `pending_keys` and against
        both cache layers via the symmetric key), runs ONE
        `predict_batch`, then replays the per-pair decisions in
        candidate order; `rules_only` skips NLI entirely. Positive
        verdicts are persisted as `pendente` unless `persist` is
        false (dry inspection). If any batch result reports NLI
        unavailable, the scan-level `error`/`nli_status` flag is set
        and affected pairs become explicit-error results rather than
        silent negatives.

        Args:
            as_of: Validity date for candidate generation; `None`
                means today.
            mode: Detection mode (`nli_only`/`rules_only`/`hybrid`).
            threshold: NLI contradiction threshold; `None` takes
                `settings.contradiction_threshold`.
            min_similarity: Candidate-generation similarity floor.
            max_pairs: Candidate-generation global cap.
            persist: Write positive pairs (existing open rows are
                reused, never duplicated); counts/results are
                identical either way.
            known_at: Knowledge-time instant for candidate generation;
                `None` means now (current belief).

        Returns:
            `ScanResult` with counts, timing, per-pair results in
            candidate order, and persisted/reused row IDs. An empty
            candidate set returns early with zeroed counts (but the
            configured `mode`).

        Raises:
            NLIUnavailableError: Defensive guard only — raised if the
                batch path is somehow reached with no classifier
                despite the explicit unavailable-error return above.
        """
        t0 = time.perf_counter()
        as_of = as_of or date.today()
        result = ScanResult(mode=mode)
        if threshold is None:
            from palimpsesto.config import settings

            threshold = settings.contradiction_threshold

        cand = await find_candidates(
            self.session,
            as_of=as_of,
            min_similarity=min_similarity,
            max_pairs=max_pairs,
            known_at=known_at,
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

        # `cache.store` is only populated in the processing loop below, so
        # duplicates WITHIN this scan must be tracked here: without this a
        # repeated pair enqueues twice, is then served from cache.store, and
        # every later pair consumes the wrong positional batch results.
        pending_keys: set[tuple[str, str, str, str, float, float]] = set()
        for pair in cand.pairs:
            ta = pair.chunk_a.text
            tb = pair.chunk_b.text
            sim = pair.similarity
            pair_meta.append((pair, sim))
            if needs_nli:
                key = cache.key(ta, tb, model, mode, threshold, sim)
                if key in self._nli_cache or key in cache.store or key in pending_keys:
                    result.n_pairs_cached += 1
                    continue
                pending_keys.add(key)
                nli_pairs_to_eval.append((ta, tb))
                nli_pairs_to_eval.append((tb, ta))

        batch_results: list[Any] = []
        if needs_nli and nli_pairs_to_eval:
            if self.nli is None:  # narrowed by `needs_nli` check above; explicit for -O
                raise NLIUnavailableError("NLI classifier unavailable")
            batch_results = await self.nli.predict_batch(nli_pairs_to_eval)
            result.n_pairs_evaluated += len(nli_pairs_to_eval)
            # NLI availability sweep: any non-ok direction flags the scan.
            # Processing continues below — affected pairs become explicit
            # per-pair error results instead of silent negatives.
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
                # Never cache error results in the cross-scan cache: an
                # unavailable result served from cache on a later scan
                # would masquerade as a clean negative (scan-level error
                # derives from fresh batches). The per-scan store DOES
                # record errors, though: a duplicate pair later in this
                # scan must be served the same error instead of consuming
                # the next pair's batch results (which would misalign
                # every subsequent pair and crash with IndexError).
                cache.store[key] = res
                if not res.error:
                    if len(self._nli_cache) >= self._cache_maxsize:
                        self._nli_cache.pop(next(iter(self._nli_cache)))
                    self._nli_cache[key] = res

            result.results.append(res)
            if res.is_contradiction:
                result.n_contradictions += 1
                if persist:
                    cid = await self._persist(pair, res, as_of)
                    if cid is not None and cid not in result.persisted_ids:
                        result.persisted_ids.append(cid)

        result.time_total_ms = (time.perf_counter() - t0) * 1000.0
        return result

    async def _persist(
        self, pair: CandidatePair, res: ContradictionResult, as_of: date | None
    ) -> int | None:
        """Persist a contradiction as `pendente`, once per open pair.

        The whole check-then-insert runs in a SAVEPOINT: a failed flush
        rolls back only this row, leaving the scan's transaction usable
        (a bare flush failure would poison the session and silently
        lose every later contradiction of the scan). If an open row
        (`candidata`/`pendente`/`confirmada`) already exists for the
        same unordered chunk pair in the same mode, its ID is returned
        and nothing is inserted — repeated scans never duplicate.
        Note the reuse key is (chunk pair, mode) only: `as_of`, score
        and threshold of the original row are kept.

        Args:
            pair: Candidate pair whose chunks the row references.
            res: Detection result (score/labels/status/mode/signals
                are stored verbatim; signals as a JSON array value).
            as_of: Validity date of the scan, stored on the row.

        Returns:
            The new or reused contradiction ID, or `None` if the
            savepoint failed (logged as a warning; the scan continues).
        """
        try:
            async with self.session.begin_nested():
                existing = (
                    (
                        await self.session.execute(
                            select(Contradiction.id).where(
                                or_(
                                    and_(
                                        Contradiction.chunk_a_id == pair.chunk_a.chunk_id,
                                        Contradiction.chunk_b_id == pair.chunk_b.chunk_id,
                                    ),
                                    and_(
                                        Contradiction.chunk_a_id == pair.chunk_b.chunk_id,
                                        Contradiction.chunk_b_id == pair.chunk_a.chunk_id,
                                    ),
                                ),
                                Contradiction.mode == res.mode,
                                Contradiction.status.in_(
                                    [
                                        ContradictionStatus.CANDIDATA,
                                        ContradictionStatus.PENDENTE,
                                        ContradictionStatus.CONFIRMADA,
                                    ]
                                ),
                            )
                        )
                    )
                    .scalars()
                    .first()
                )
                if existing is not None:
                    return int(existing)
                # Canonical order (a < b): enforced by ck_chunks_ordered
                # and the partial unique index; the unordered reuse
                # check above already treats (a, b) and (b, a) as one.
                # Directional fields must swap WITH the ids or the stored
                # A->B evidence would describe the opposite direction.
                swapped = pair.chunk_a.chunk_id > pair.chunk_b.chunk_id
                low_id, high_id = sorted((pair.chunk_a.chunk_id, pair.chunk_b.chunk_id))
                contradiction = Contradiction(
                    chunk_a_id=low_id,
                    chunk_b_id=high_id,
                    nli_score=res.score,
                    nli_label=res.nli_ba if swapped else res.nli_ab,
                    status=ContradictionStatus.PENDENTE,
                    nli_status=res.nli_status,
                    mode=res.mode,
                    nli_score_ab=res.nli_score_ba if swapped else res.nli_score_ab,
                    nli_score_ba=res.nli_score_ab if swapped else res.nli_score_ba,
                    as_of=as_of,
                    # JSON/JSONB column: pass the list itself. Dumping
                    # to a string double-encoded it, so readback was
                    # the string '["numeric_conflict"]', not a list.
                    signals=list(res.signals),
                )
                self.session.add(contradiction)
                await self.session.flush()
                return contradiction.id
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to persist contradiction: %s", e)
            return None


__all__ = ["ContradictionService", "ScanResult"]

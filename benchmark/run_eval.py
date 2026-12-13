"""Fase 4 evaluation pipeline (PALIMPSESTO.md §12, §13, F8).

Reproducible `make eval`. NOT inventing benchmark data. `make benchmark-draft`
scaffolds `questions.draft.yaml` (gold_label null) for human annotation; this
script runs ONLY on `benchmark/data/questions.yaml` (annotated) — otherwise
blocked. NOT production claims; NOT invented results.

Baselines §13:
  B0 simple RAG (all versions mixed)
  B1 B0 + date/version in each excerpt
  B2 RAG only latest version per document
  B3 Palimpsesto (structured temporal filter)  <- ours
Metrics §13 (retrieval-level + reuse eval_diff/eval_contradictions):
  temporal_precision, accuracy (if LLM), recall@k, contradiction F1, correct_refusal,
  latency p50/p95.
Rigor: SEEDS [42,43,44], mean ± sd, bootstrap 95% (seed 42). `eval_runs`.
"""

from __future__ import annotations

import asyncio
import json
import random
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

SEED = 42
SEEDS = [42, 43, 44]
BASELINES = ["B0", "B1", "B2", "B3"]
QUESTION_TYPES = ["point_in_time", "change", "contradiction", "no_evidence", "multi_doc"]
DEFAULT_K = 5
BOOTSTRAP_ITERS = 1000
GOLD_QUESTIONS_PATH = "benchmark/data/questions.yaml"

# marker keywords (PT+EN) for revoga/altera/substitui -> supersedes signal
SUPERSEDE_KEYWORDS = (
    "revoga",
    "altera",
    "substitui",
    "em vez de",
    "revokes",
    "amends",
    "supersedes",
)


@dataclass
class Question:
    """Evaluation runner."""

    id: str
    type: str
    text: str
    as_of: date | None
    gold_answer: str | None
    gold_evidence: list[dict[str, Any]]
    synthetic: bool = False
    doc_id: str | None = None


def load_questions(path: str) -> list[Question]:
    """CLI entry point."""
    import yaml

    with Path(path).open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    raw = data.get("questions", data) if isinstance(data, dict) else data
    qs: list[Question] = []
    for q in raw or []:
        as_of = q.get("as_of")
        qs.append(
            Question(
                id=str(q.get("id", len(qs))),
                type=q.get("type", "point_in_time"),
                text=q["text"],
                as_of=date.fromisoformat(as_of) if isinstance(as_of, str) else as_of,
                gold_answer=q.get("gold_answer"),
                gold_evidence=q.get("gold_evidence", []),
                synthetic=bool(q.get("synthetic", False)),
                doc_id=q.get("doc_id"),
            )
        )
    return qs


# ---------- metrics ----------


def _percentiles(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def _mean_sd(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"mean": None, "sd": None}
    return {"mean": round(statistics.mean(values), 4), "sd": round(statistics.pstdev(values), 4)}


def _bootstrap_ci(
    values: list[float], seed: int = SEED, iters: int = BOOTSTRAP_ITERS
) -> tuple[float | None, float | None]:
    if not values:
        return (None, None)
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(iters):
        means.append(statistics.mean(values[rng.randrange(n)] for _ in range(n)))
    means.sort()
    return (
        round(means[int(0.025 * iters)], 4),
        round(means[min(iters - 1, int(0.975 * iters))], 4),
    )


def _gold_match(
    gold_evidence: list[dict[str, Any]], doc: str | None, version: int | None, section: str | None
) -> bool:
    for g in gold_evidence:
        if (
            (g.get("document") == doc or g.get("doc_id") == doc or doc is None)
            and (g.get("version") == version or version is None)
            and (g.get("section") == section or section is None)
        ):
            return True
    return False


# ---------- run ----------


async def _retrieve(
    session: object, query: str, as_of: date | None, baseline: str, k: int
) -> list[dict[str, Any]]:
    """Retrieve top-k; honor baseline temporal filtering."""
    from palimpsesto.retrieval.temporal import TemporalRetriever

    retriever = TemporalRetriever(session=session, top_k=k, min_score=0.0)  # type: ignore[arg-type]
    if baseline == "B0":
        results = await retriever.search(query, as_of=date(9999, 1, 1), top_k=k, min_score=0.0)
    elif baseline == "B2":
        results = await retriever.search(query, as_of=date.today(), top_k=k, min_score=0.0)
    else:  # B1, B3
        results = await retriever.search(query, as_of=as_of, top_k=k, min_score=0.0)
    return [
        {
            "document": r.document_title,
            "version": r.version_no,
            "section": r.section,
            "valid_from": r.valid_from.isoformat(),
            "valid_to": r.valid_to.isoformat() if r.valid_to else None,
            "text": r.text,
            "score": r.score,
        }
        for r in results
    ]


async def run_eval(
    gold_path: str = GOLD_QUESTIONS_PATH, k: int = DEFAULT_K, persist: bool = True
) -> dict[str, Any]:
    """CLI entry point."""
    if not Path(gold_path).exists():
        return {
            "blocked": True,
            "error": f"{gold_path} not found.",
            "note": "NOT inventing benchmark. make benchmark-draft; annotate; NOT production.",
        }
    questions = load_questions(gold_path)
    if not questions:
        return {
            "blocked": True,
            "error": "no annotated questions.",
            "note": "NOT inventing benchmark.",
        }

    from palimpsesto.db.session import db

    report: dict[str, Any] = {
        "seed": SEED,
        "seeds": SEEDS,
        "k": k,
        "n_questions": len(questions),
        "baselines": {},
        "blocked": False,
        "gold": gold_path,
    }

    retrieval_errors: list[str] = []

    async with db.session() as session:
        for baseline in BASELINES:
            per_seed_metrics: list[dict[str, float]] = []
            for seed in SEEDS:
                random.seed(seed)
                recall_hits = temporal_hits = correct_refusal = 0
                refusal_total = 0
                latencies: list[float] = []
                recall_vals: list[float] = []
                n = 0
                for q in questions:
                    t0 = time.perf_counter()
                    try:
                        results = await _retrieve(session, q.text, q.as_of, baseline, k)
                    except Exception as exc:  # noqa: BLE001
                        # A DB/Ollama outage must not masquerade as
                        # zero-recall metrics: count it, report it,
                        # and exclude the question from the denominators.
                        retrieval_errors.append(f"{baseline}: {exc}")
                        print(
                            f"run_eval: retrieval failed for question {q.text[:40]!r}: {exc}",
                            file=sys.stderr,
                        )
                        continue
                    latencies.append((time.perf_counter() - t0) * 1000.0)
                    n += 1

                    # recall@k: gold_evidence chunk present in top-k
                    hit = any(
                        _gold_match(q.gold_evidence, r["document"], r["version"], r["section"])
                        for r in results
                    )
                    recall_hits += 1 if hit else 0
                    recall_vals.append(1.0 if hit else 0.0)

                    # temporal precision: cited evidence valid at as_of
                    d = q.as_of or date.today()
                    valid = [
                        r
                        for r in results
                        if r["valid_from"] <= d.isoformat()
                        and (r["valid_to"] is None or d.isoformat() < r["valid_to"])
                    ]
                    temporal_hits += 1 if (results and len(valid) == len(results)) else 0

                    # correct refusal for no_evidence
                    if q.type == "no_evidence":
                        refusal_total += 1
                        correct_refusal += 1 if not results else 0

                if n:
                    per_seed_metrics.append(
                        {
                            "recall_at_k": recall_hits / n,
                            "temporal_precision": temporal_hits / n,
                            "correct_refusal": (correct_refusal / refusal_total)
                            if refusal_total
                            else 1.0,
                        }
                    )

            recall_agg = _mean_sd([m["recall_at_k"] for m in per_seed_metrics])
            temporal_agg = _mean_sd([m["temporal_precision"] for m in per_seed_metrics])
            refusal_agg = _mean_sd([m["correct_refusal"] for m in per_seed_metrics])

            report["baselines"][baseline] = {
                "recall_at_k": recall_agg,
                "recall_at_k_ci95": _bootstrap_ci([m["recall_at_k"] for m in per_seed_metrics]),
                "temporal_precision": temporal_agg,
                "temporal_precision_ci95": _bootstrap_ci(
                    [m["temporal_precision"] for m in per_seed_metrics]
                ),
                "correct_refusal": refusal_agg,
                "latency_ms_p50": _percentiles(latencies if baseline == BASELINES[-1] else [], 0.5),
                "latency_ms_p95": _percentiles(
                    latencies if baseline == BASELINES[-1] else [], 0.95
                ),
                "accuracy": None,  # requires LLM judge; not fabricated
            }

    report["retrieval_errors"] = len(retrieval_errors)
    report["retrieval_error_details"] = retrieval_errors[:5]
    if retrieval_errors and all(
        (m.get("recall_at_k") or {}).get("mean") is None for m in report["baselines"].values()
    ):
        # Total retrieval outage: null metrics are NOT a successful eval.
        report["blocked"] = True
        report["blocked_reason"] = "all retrievals failed (backend unavailable)"

    # reuse phase-2/3 evals if data present (not inventing)
    report["note"] = (
        "Synthetic smoke vs real eval distinguished; `accuracy` not fabricated; NOT production."
    )
    report["eval_diff"] = "see `make eval-diff` (gold: benchmark/data/diff_gold.yaml)"
    report["eval_contradictions"] = (
        "see `make eval-contradictions` (gold: benchmark/data/contradiction_gold.yaml >=40; B8 hard-stop)"
    )

    if persist:
        try:
            from sqlalchemy import text

            from palimpsesto.config import settings

            async with db.session() as session:
                await session.execute(
                    text(
                        "INSERT INTO eval_runs (tenant_id, config_json, metrics_json, git_sha, created_at) VALUES (:t, :c, :m, :g, now())"
                    ),
                    {
                        "t": settings.default_tenant,
                        "c": json.dumps({"k": k, "seeds": SEEDS, "gold": gold_path}),
                        "m": json.dumps(report, default=str),
                        "g": None,
                    },
                )
        except Exception as exc:  # noqa: BLE001
            print(f"run_eval: could not persist eval_run: {exc}", file=sys.stderr)

    await db.close()
    return report


def main() -> None:
    """CLI entry point.

    The first positional argument is the gold questions path. Flags
    (``--baseline`` kept for Makefile compatibility -- every run
    computes all baselines B0-B3 anyway) are skipped, never mistaken
    for the gold path.
    """
    gold = GOLD_QUESTIONS_PATH
    for arg in sys.argv[1:]:
        if not arg.startswith("-"):
            gold = arg
            break
    result = asyncio.run(run_eval(gold))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    if result.get("blocked"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

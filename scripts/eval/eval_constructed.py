"""Constructed temporal benchmark exploratory eval (LS4.5) — CONSTRUCTED, NOT B8.

Answers are mechanically derived from real versions, so this needs no
annotator. Retrieval-level exploratory metrics at `as_of`:
- answerable: `answer_in_context` (gold answer appears in retrieved chunks),
  `version_recall` (gold evidence version retrieved; mapped via `valid_from`).
- no_evidence: `correct_absence` (the absent span is NOT retrieved at as_of).
Reported per template and answerable/unanswerable with bootstrap 95% CIs.
`make eval` (human `questions.yaml`) stays blocked; this runs on the draft.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

import yaml

BANNER = "CONSTRUCTED — NOT B8"
SEED = 42
BOOTSTRAP_ITERS = 1000
TOP_K = 5


def dataset_hash(path: Path) -> str:
    """SHA-256 of the questions file bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bootstrap_mean(
    values: list[float], seed: int = SEED, iters: int = BOOTSTRAP_ITERS
) -> tuple[float | None, float | None, float | None]:
    """Mean + 95% percentile bootstrap CI."""
    if not values:
        return None, None, None
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(iters))
    return (
        round(sum(values) / n, 4),
        round(means[int(0.025 * iters)], 4),
        round(means[int(0.975 * iters) - 1], 4),
    )


def _strip_span(question: str) -> str:
    """Remove the quoted span so the query does not leak the answer."""
    return re.sub(r"«[^»]*»", " ", question).strip()


def _gold_version_no(
    manifest_entry: dict[str, Any], db_versions: dict[tuple[str, str], int]
) -> int | None:
    """Map a manifest entry to a DB version_no via (title, valid_from)."""
    return db_versions.get((str(manifest_entry["title"]), str(manifest_entry["valid_from"])[:10]))


async def evaluate(
    root: Path,
    *,
    limit: int | None = None,
    persist: bool = False,
    top_k: int = TOP_K,
    alpha: float | None = None,
    min_score: float = 0.0,
) -> dict[str, Any]:
    """Run the constructed exploratory eval; return a provenance-tagged report."""
    import os

    os.environ.setdefault("PALIMPSESTO_ENVIRONMENT", "development")
    from sqlalchemy import text

    from palimpsesto.db.session import db
    from palimpsesto.retrieval.temporal import TemporalRetriever

    qpath = root / "data/benchmark/questions.draft.yaml"
    qdata = yaml.safe_load(qpath.read_text(encoding="utf-8"))
    questions = qdata["questions"]
    if limit is not None:
        questions = questions[:limit]
    manifest = yaml.safe_load((root / "data/manifest.yaml").read_text(encoding="utf-8"))
    by_rev = {str(e["revision_id"]): e for e in manifest["entries"]}

    tenant = "benchmark"
    per_template: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    answerable_scores: list[float] = []
    absence_scores: list[float] = []
    n_answerable = n_unanswerable = 0
    empty_retrieval = 0
    no_evidence_with_results = 0

    async with db.session(tenant_id=tenant) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT d.title, v.valid_from, v.version_no FROM document_versions v "
                    "JOIN documents d ON d.id = v.document_id WHERE v.tenant_id = :t"
                ),
                {"t": tenant},
            )
        ).all()
        if not rows:
            raise RuntimeError(
                f"tenant {tenant!r} has no document versions; ingest the corpus first"
            )
        db_versions = {(str(r[0]), str(r[1])[:10]): int(r[2]) for r in rows}
        retriever = TemporalRetriever(session, top_k=top_k, min_score=min_score)

        for q in questions:
            # The generated question is the honest query (it includes the excerpt);
            # `answer_in_context` then checks the gold answer in retrieved context.
            query = str(q["text"])
            as_of = date.fromisoformat(str(q["as_of"])[:10])
            results = await retriever.search(query, as_of=as_of, top_k=top_k, hybrid_alpha=alpha)
            context = " \n".join(r.text for r in results)
            retrieved_versions = {int(r.version_no) for r in results}
            template = str(q.get("template_id", "unknown"))
            if q.get("answerable"):
                n_answerable += 1
                if not results:
                    empty_retrieval += 1
                gold = str(q.get("gold_answer") or "")
                in_context = 1.0 if gold and gold in context else 0.0
                evidence = (q.get("gold_evidence") or [{}])[0]
                entry = by_rev.get(str(evidence.get("version")))
                gold_vno = _gold_version_no(entry, db_versions) if entry else None
                version_recall = (
                    1.0 if gold_vno is not None and gold_vno in retrieved_versions else 0.0
                )
                # `first_version_with` gold is a revision id, not text: only
                # version_recall is meaningful there (answer_in_context N/A).
                if template != "first_version_with":
                    answerable_scores.append(in_context)
                    per_template[template]["answer_in_context"].append(in_context)
                per_template[template]["version_recall"].append(version_recall)
            else:
                n_unanswerable += 1
                if results:
                    no_evidence_with_results += 1
                span = str((q.get("answer_span") or {}).get("text") or "")
                absent = 0.0 if span and span in context else 1.0
                absence_scores.append(absent)
                per_template[template]["correct_absence"].append(absent)

        await db.close()
        if n_answerable and empty_retrieval == n_answerable:
            raise RuntimeError(
                "retrieval returned nothing for every answerable question "
                "(embeddings unavailable and BM25 below min_score?); refusing to report degenerate metrics"
            )
    report: dict[str, Any] = {
        "banner": BANNER,
        "provenance_class": "CONSTRUCTED",
        "dataset_hash": dataset_hash(qpath),
        "n": len(questions),
        "n_answerable": n_answerable,
        "n_unanswerable": n_unanswerable,
        "top_k": top_k,
        "answerable": {
            "answer_in_context": bootstrap_mean(answerable_scores),
        },
        "no_evidence": {
            "correct_absence": bootstrap_mean(absence_scores),
        },
        "per_template": {
            tpl: {metric: bootstrap_mean(vals) for metric, vals in metrics.items()}
            for tpl, metrics in sorted(per_template.items())
        },
        "note": "Retrieval-level exploratory metrics at as_of (query = generated question). NOT B8; NOT human-verified. make eval (questions.yaml) stays blocked.",
        "empty_retrieval_answerable": empty_retrieval,
        "no_evidence_with_results": no_evidence_with_results,
        "git_sha": _git_sha(root),
    }
    if persist:
        await _persist(report)
    return report


def _git_sha(root: Path) -> str:
    import subprocess

    try:
        res = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
        )  # noqa: S603
    except FileNotFoundError:
        return "unknown"  # git not installed (e.g. minimal runtime image)
    return res.stdout.strip() if res.returncode == 0 else "unknown"


async def _persist(report: dict[str, Any]) -> None:
    import os

    from palimpsesto.db.models import EvalRun
    from palimpsesto.db.session import db

    async def save() -> None:
        os.environ.setdefault("PALIMPSESTO_ENVIRONMENT", "development")
        async with db.session() as session:
            session.add(
                EvalRun(
                    config_json=json.dumps(
                        {
                            "dataset_hash": report["dataset_hash"],
                            "split": "constructed",
                            "provenance_class": "CONSTRUCTED",
                            "top_k": report["top_k"],
                        },
                        ensure_ascii=False,
                    ),
                    metrics_json=json.dumps(report, ensure_ascii=False),
                    git_sha=report.get("git_sha"),
                )
            )
            await session.commit()
        await db.close()

    await save()


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--top-k", type=int, default=TOP_K)
    parser.add_argument(
        "--alpha",
        type=float,
        default=None,
        help="hybrid alpha (0=BM25, 1=vector, default settings)",
    )
    parser.add_argument("--min-score", type=float, default=0.0)
    parser.add_argument("--persist", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    print(
        json.dumps(
            asyncio.run(
                evaluate(
                    root,
                    limit=args.limit,
                    persist=args.persist,
                    top_k=args.top_k,
                    alpha=args.alpha,
                    min_score=args.min_score,
                )
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

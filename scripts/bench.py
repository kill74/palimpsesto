"""Reproducible micro-benchmarks (median + IQR, fixed seed, real environment).

Measures pure-CPU hot paths only; it is NOT an end-to-end latency claim.
Results are written to `docs/perf/bench.md` as measured numbers.
"""

from __future__ import annotations

import json
import platform
import random
import statistics
import sys
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REPEATS = 10
SEED = 42


def _measure(fn: Callable[[], Any]) -> dict[str, float]:
    """Run `fn` REPEATS times; return median and IQR in milliseconds."""
    timings: list[float] = []
    for _ in range(REPEATS):
        start = time.perf_counter()
        fn()
        timings.append((time.perf_counter() - start) * 1000.0)
    timings.sort()
    q1 = timings[len(timings) // 4]
    q3 = timings[(3 * len(timings)) // 4]
    return {"median_ms": round(statistics.median(timings), 3), "iqr_ms": round(q3 - q1, 3)}


def run() -> dict[str, Any]:
    """Measure each scenario and return the full report."""
    from palimpsesto.temporal.align import Section, align_sections
    from palimpsesto.temporal.classify import change_kind, extract_numbers_and_dates

    rng = random.Random(SEED)
    big_text = " ".join(f"palavra{i} 12/01/2020 {i}% não" for i in range(20000))
    sections_a = [
        Section(title=f"s{i}", text=f"texto da secção {i} com números {i}", index=i,
                embedding=[rng.random() for _ in range(64)])
        for i in range(50)
    ]
    sections_b = [
        Section(title=f"s{i}", text=f"texto da secção {i} com números {i + 1}", index=i,
                embedding=[rng.random() for _ in range(64)])
        for i in range(50)
    ]

    class _S:
        pass

    retriever = __import__("palimpsesto.retrieval.temporal", fromlist=["TemporalRetriever"]).TemporalRetriever(_S())

    scenarios: dict[str, Callable[[], Any]] = {
        "align_50x50_embedding": lambda: align_sections(sections_a, sections_b),
        "extract_numbers_1MB": lambda: extract_numbers_and_dates(big_text),
        "change_kind_1MB": lambda: change_kind(big_text, big_text + " 99"),
        "tsquery_long": lambda: retriever._build_tsquery("qual o valor do prazo em 2024-01-01 " * 100),
    }
    results = {name: _measure(fn) for name, fn in scenarios.items()}
    return {
        "generated_at": date.today().isoformat(),
        "seed": SEED,
        "repeats": REPEATS,
        "environment": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
        },
        "scenarios": results,
        "note": "micro-benchmarks, not end-to-end latency; SLOs not claimed",
    }


def write_report(report: dict[str, Any], path: Path) -> None:
    """Render the report as a Markdown table."""
    lines = [
        "# Benchmarks (measured)",
        "",
        f"> Gerado por `make bench` (`scripts/bench.py`) em {report['generated_at']} · seed {report['seed']} · "
        f"{report['repeats']} repetições · Python {report['environment']['python']} · {report['environment']['platform']}",
        f"> {report['note']}.",
        "",
        "| cenário | mediana (ms) | IQR (ms) |",
        "|---|---|---|",
    ]
    for name, value in report["scenarios"].items():
        lines.append(f"| `{name}` | {value['median_ms']} | {value['iqr_ms']} |")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    """Run benchmarks and write the report."""
    report = run()
    write_report(report, ROOT / "docs/perf/bench.md")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

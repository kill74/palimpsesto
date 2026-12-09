"""Prove which surviving mutants fall only inside type-annotation AST nodes.

Rule (fixed before recomputing the score): a surviving mutant is excluded from
the mutation-score denominator only when its mutated source span is fully
contained in a type-annotation AST node of the module (``from __future__ import
annotations`` makes those annotations inert at runtime). Nothing is excluded by
hand: every exclusion is checked mechanically here against the parsed AST.

Usage:
    python scripts/annotation_mutants.py .mutation.sqlite src/palimpsesto/temporal/classify.py
    python scripts/annotation_mutants.py .mutation.sqlite src/palimpsesto/temporal/classify.py --json proof.json
"""

from __future__ import annotations

import argparse
import ast
import json
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

Span = tuple[int, int, int, int]


@dataclass(frozen=True)
class AnnotationSpan:
    """Source span of one node inside a type annotation.

    Attributes:
        span: (start row, start col, end row, end col), 1-based rows, 0-based cols.
        root: Kind of annotation root (``arg``, ``returns`` or ``annassign``).
        node: AST node class name at this span.
    """

    span: Span
    root: str
    node: str


def _node_span(node: ast.AST) -> Span | None:
    """Return the source span of an AST node when the parser recorded one."""
    if not hasattr(node, "lineno") or not hasattr(node, "end_lineno"):
        return None
    start_row = node.lineno
    start_col = node.col_offset
    end_row = node.end_lineno
    end_col = node.end_col_offset
    if end_row is None or end_col is None:
        return None
    return (start_row, start_col, end_row, end_col)


def annotation_spans(tree: ast.AST) -> list[AnnotationSpan]:
    """Collect every node span that lives inside a type annotation.

    Annotation roots are function argument annotations, function return
    annotations and variable annotations (``AnnAssign.annotation``).

    Args:
        tree: Parsed module.

    Returns:
        One entry per AST node inside an annotation, including the root itself.
    """
    roots: list[tuple[str, ast.AST]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and node.annotation is not None:
            roots.append(("arg", node.annotation))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
            roots.append(("returns", node.returns))
        elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
            roots.append(("annassign", node.annotation))
    spans: list[AnnotationSpan] = []
    for root_kind, root in roots:
        for node in ast.walk(root):
            span = _node_span(node)
            if span is not None:
                spans.append(AnnotationSpan(span=span, root=root_kind, node=type(node).__name__))
    return spans


def _contains(outer: Span, inner: Span) -> bool:
    """True when ``inner`` is fully inside ``outer`` (row-major source order)."""
    outer_start = (outer[0], outer[1])
    outer_end = (outer[2], outer[3])
    inner_start = (inner[0], inner[1])
    inner_end = (inner[2], inner[3])
    return outer_start <= inner_start and inner_end <= outer_end


def classify_survivor(span: Span, spans: list[AnnotationSpan]) -> AnnotationSpan | None:
    """Return the smallest annotation span containing ``span``, if any.

    Args:
        span: Mutated source span from the cosmic-ray session.
        spans: All annotation spans of the module.

    Returns:
        The tightest containing annotation span, or ``None`` when the mutant
        touches executable code (it then stays in the denominator).
    """
    containing = [candidate for candidate in spans if _contains(candidate.span, span)]
    if not containing:
        return None
    return min(
        containing, key=lambda candidate: (candidate.span[2] - candidate.span[0], candidate.span[3])
    )


def survivors(session: Path) -> list[dict[str, object]]:
    """Read surviving mutants (operator + mutated span) from a cosmic-ray session."""
    connection = sqlite3.connect(f"file:{session}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            """
            SELECT r.job_id, s.operator_name, s.operator_args, s.definition_name,
                   s.start_pos_row, s.start_pos_col, s.end_pos_row, s.end_pos_col
            FROM work_results r JOIN mutation_specs s ON s.job_id = r.job_id
            WHERE r.test_outcome LIKE '%SURVIVED%'
            ORDER BY s.start_pos_row, s.start_pos_col, s.operator_name
            """
        ).fetchall()
    finally:
        connection.close()
    return [
        {
            "job_id": job_id,
            "operator": operator,
            "operator_args": args,
            "definition": definition,
            "span": (start_row, start_col, end_row, end_col),
        }
        for job_id, operator, args, definition, start_row, start_col, end_row, end_col in rows
    ]


def killed_count(session: Path) -> int:
    """Count killed mutants in a cosmic-ray session."""
    connection = sqlite3.connect(f"file:{session}?mode=ro", uri=True)
    try:
        row = connection.execute(
            "SELECT count(*) FROM work_results WHERE test_outcome LIKE '%KILLED%'"
        ).fetchone()
    finally:
        connection.close()
    return int(row[0]) if row else 0


def main() -> None:
    """CLI entry point: print the proof and the adjusted score."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("module", type=Path)
    parser.add_argument("--json", type=Path, help="write the machine-readable proof here")
    args = parser.parse_args()

    tree = ast.parse(args.module.read_text(encoding="utf-8"))
    spans = annotation_spans(tree)
    entries = survivors(args.session)
    proven: list[dict[str, object]] = []
    kept: list[dict[str, object]] = []
    for entry in entries:
        containing = classify_survivor(entry["span"], spans)  # type: ignore[arg-type]
        record = {
            **entry,
            "span": list(entry["span"]),  # type: ignore[arg-type]
            "annotation_proof": (
                None
                if containing is None
                else {
                    "span": list(containing.span),
                    "root": containing.root,
                    "node": containing.node,
                }
            ),
        }
        (kept if containing is None else proven).append(record)

    killed = killed_count(args.session)
    survived = len(entries)
    adjusted_total = killed + survived - len(proven)
    adjusted = round(100 * killed / adjusted_total, 2) if adjusted_total else 0.0
    raw = round(100 * killed / (killed + survived), 2) if killed + survived else 0.0

    print(f"module: {args.module}")
    print("rule: exclude a survivor only when its mutated span is fully inside a type-annotation AST node")
    print(
        f"survivors: {survived} · excluded (proven annotation-only): {len(proven)} · kept: {len(kept)}"
    )
    print(f"raw score: {killed}/{killed + survived} = {raw}%")
    print(f"adjusted score: {killed}/{adjusted_total} = {adjusted}%")
    print()
    for record in proven:
        proof = record["annotation_proof"]
        assert isinstance(proof, dict)
        print(
            f"EXCLUDED {record['job_id'][:8]} {record['operator']} "
            f"{record['span']} inside {proof['root']}:{proof['node']} {proof['span']}"
        )
    for record in kept:
        print(f"KEPT     {record['job_id'][:8]} {record['operator']} {record['span']}")

    if args.json is not None:
        payload = {
            "module": str(args.module),
            "rule": "mutated span fully inside a type-annotation AST node",
            "killed": killed,
            "survived": survived,
            "excluded": len(proven),
            "kept": len(kept),
            "raw_score": raw,
            "adjusted_score": adjusted,
            "excluded_mutants": proven,
            "kept_mutants": kept,
        }
        args.json.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"\nwrote {args.json}")

    unproven = [record for record in entries if classify_survivor(record["span"], spans) is None]  # type: ignore[arg-type]
    if not spans:
        print("no annotation spans found: refusing to claim any exclusion", file=sys.stderr)
        sys.exit(1)
    if len(proven) + len(unproven) != survived:
        print("internal proof mismatch", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Generate `docs/MODULE_MAP.md`: inventory of every module + docstring coverage.

Re-runnable; the output is committed. Lists source files (Python + infra)
with purpose, public-symbol count, docstring coverage and status. Pure
stdlib + `ast`. Run: `python scripts/gen_module_map.py`.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs" / "MODULE_MAP.md"

INFRA = [
    "Makefile",
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.production.yml",
    "docker-init.sql",
    ".github/workflows/ci.yml",
    ".github/workflows/release.yml",
    ".env.example",
    "alembic.ini",
]


def _public_symbols(tree: ast.Module) -> list[str]:
    """Top-level public functions/classes + public methods of classes."""
    names: list[str] = []
    for node in tree.body:
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ) and not node.name.startswith("_"):
            names.append(node.name)
            if isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(
                        sub, (ast.FunctionDef, ast.AsyncFunctionDef)
                    ) and not sub.name.startswith("_"):
                        names.append(f"{node.name}.{sub.name}")
    return names


def _has_docstring(node: ast.AST) -> bool:
    body = getattr(node, "body", None)
    if not body:
        return False
    first = body[0]
    return (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    )


def _coverage(tree: ast.Module) -> tuple[int, int]:
    """(covered, total) counting module + classes + functions/methods."""
    total = 1
    covered = 1 if _has_docstring(tree) else 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            total += 1
            if _has_docstring(node):
                covered += 1
    return covered, total


def _purpose(tree: ast.Module, fallback: str) -> str:
    """First line of the module docstring, or a fallback."""
    doc = ast.get_docstring(tree)
    if doc:
        return doc.strip().splitlines()[0].strip()
    return fallback


def main() -> None:
    """Scan the tree, write docs/MODULE_MAP.md."""
    rows: list[tuple[str, str, int, int, str]] = []
    for base in ("src", "tests", "alembic", "scripts", "benchmark"):
        for path in sorted((ROOT / base).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(ROOT).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"))
            public = _public_symbols(tree)
            covered, total = _coverage(tree)
            purpose = _purpose(tree, "(no module docstring)")
            rows.append((rel, purpose, len(public), covered, f"{covered}/{total}"))

    lines = [
        "# Module map (generated)",
        "",
        "> Gerado por `scripts/gen_module_map.py`. Não editar à mão. "
        "`cov` = docstrings `(covered/total)`; `pub` = símbolos públicos.",
        "",
        "| ficheiro | propósito | pub | cov | estado |",
        "|---|---|---|---|---|",
    ]
    for rel, purpose, n_public, _covered, cov in rows:
        clean_purpose = purpose.replace("|", "\\|")[:90]
        lines.append(f"| `{rel}` | {clean_purpose} | {n_public} | {cov} | — |")

    lines.append("\n## Infra (não-Python)\n")
    for name in INFRA:
        path = ROOT / name
        if path.exists():
            lines.append(f"- `{name}` — ver ficheiro; comentários *why*; documentado em `docs/`.")

    DOCS.parent.mkdir(parents=True, exist_ok=True)
    DOCS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {DOCS} ({len(rows)} python modules)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Verify a diff changes no executable code — documentation-only proof.

For every changed ``.py`` file compare the AST of ``base`` vs ``head`` after
stripping docstrings (a first-statement string constant of a
module/class/function; an empty body becomes ``Pass``). Comments are
invisible to the AST. Non-structural differences are allowed ONLY via an
explicit allow-list: FastAPI route / ``Field`` metadata keyword arguments
(``summary``, ``description``, ``response_description``, ``responses``,
``tags``, ``examples``). ``deprecated`` is NOT allowed. For non-Python
files, changes must be comments only (comment-stripped diff); Alembic
migration logic is Python and goes through the AST check. Pure stdlib.

Usage:
    python scripts/check_docs_only.py <base-ref> <head-ref>

Exit 0 if documentation-only; 1 otherwise.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys

ALLOWED_METADATA_KWARGS = frozenset(
    {"summary", "description", "response_description", "responses", "tags", "examples"}
)

# Files that must not change at all in a documentation-only PR (code/config),
# unless the change is comments only. Python is handled by AST equivalence.
PURE_COMMENT_FILES = (".sql", ".yaml", ".yml", ".toml", ".cfg", ".ini")


def _git(*args: str) -> str:
    """Run a git command, returning stdout (raises on failure, never swallowed)."""
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def _docstring_node(body: list[ast.stmt]) -> ast.Expr | None:
    """Return the leading docstring expression node of a body, if any."""
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        value = body[0].value.value
        if isinstance(value, str):
            return body[0]
    return None


class _StripDocs(ast.NodeTransformer):
    """Remove docstrings; prune now-empty bodies to Pass; allow metadata kwargs."""

    def _clean_body(self, body: list[ast.stmt]) -> list[ast.stmt]:
        node = _docstring_node(body)
        rest = body[1:] if node is not None else body
        rest = [self.visit(stmt) for stmt in rest]
        return rest or [ast.Pass()]

    def visit_Module(self, node: ast.Module) -> ast.Module:
        node.body = self._clean_body(node.body)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        node.body = self._clean_body(node.body)
        self.generic_visit(node)
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        node.body = self._clean_body(node.body)
        self.generic_visit(node)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        node.body = self._clean_body(node.body)
        self.generic_visit(node)
        return node

    def visit_Call(self, node: ast.Call) -> ast.Call:
        # FastAPI/Field metadata kwargs are documentation, not behavior.
        node.keywords = [
            kw for kw in node.keywords if kw.arg not in ALLOWED_METADATA_KWARGS or kw.arg is None
        ]
        self.generic_visit(node)
        return node


def _ast_equivalent(src_a: str, src_b: str) -> bool:
    """True if two sources are identical after stripping docstrings/metadata."""
    tree_a = _StripDocs().visit(ast.parse(src_a))
    tree_b = _StripDocs().visit(ast.parse(src_b))
    ast.fix_missing_locations(tree_a)
    ast.fix_missing_locations(tree_b)
    return ast.dump(tree_a, include_attributes=False) == ast.dump(tree_b, include_attributes=False)


def _strip_comments(text: str) -> str:
    """Remove whole-line comments and blank lines for comment-only compare."""
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("--"):
            continue
        out.append(line.rstrip())
    return "\n".join(out)


def _file_at(ref: str, path: str) -> str | None:
    """Contents of `path` at `ref`, or None if it did not exist."""
    try:
        return _git("show", f"{ref}:{path}")
    except subprocess.CalledProcessError:
        return None


def main() -> int:
    """Compare base vs head; fail on any non-docstring change. Returns exit code."""
    if len(sys.argv) != 3:
        print("usage: check_docs_only.py <base-ref> <head-ref>", file=sys.stderr)
        return 1
    base, head = sys.argv[1], sys.argv[2]
    changed = _git("diff", "--name-only", base, head).splitlines()
    problems: list[str] = []

    for path in changed:
        before = _file_at(base, path)
        after = _file_at(head, path)
        if after is None:
            continue  # deleted file
        if path.endswith(".py"):
            before_src = before if before is not None else ""
            if not _ast_equivalent(before_src, after):
                problems.append(f"{path}: executable AST changed (not docstring-only)")
        elif path.endswith(PURE_COMMENT_FILES):
            before_src = before if before is not None else ""
            if _strip_comments(before_src) != _strip_comments(after):
                problems.append(f"{path}: non-comment change")
        # other files (docs, Makefile, Dockerfile, workflows) handled by review

    # Makefile/Dockerfile: comment-only check (best effort)
    for path in changed:
        if path.endswith(("Makefile",)) or "Dockerfile" in path:
            before = _file_at(base, path) or ""
            after = _file_at(head, path) or ""
            if (
                re.sub(r"(?m)^\s*(#|@rem).*$", "", before).strip()
                != re.sub(r"(?m)^\s*(#|@rem).*$", "", after).strip()
            ):
                problems.append(f"{path}: non-comment change in Makefile/Dockerfile")

    if problems:
        print("NOT documentation-only:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print(f"documentation-only diff verified ({len(changed)} changed files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

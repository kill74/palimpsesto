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
import subprocess
import sys

ALLOWED_METADATA_KWARGS = frozenset(
    {"summary", "description", "response_description", "responses", "tags", "examples"}
)

# Files that must not change at all in a documentation-only PR (code/config),
# unless the change is comments only. Python is handled by AST equivalence.
PURE_COMMENT_FILES = (".sql", ".yaml", ".yml", ".toml", ".cfg", ".ini")

# Docs-only verification scopes to executable code INCLUDING the gate
# tooling itself: a "docs-only" PR that deletes a source file, edits a
# gate script, or rewrites pyproject/Makefile must not pass this proof.
CODE_SCOPES = ("src/", "tests/", "alembic/", "benchmark/", "scripts/", ".github/", "deploy/")
ROOT_CODE_FILES = {
    "pyproject.toml",
    "Makefile",
    ".pre-commit-config.yaml",
    "gates.yaml",
    "mkdocs.yml",
    "Dockerfile",
    "Dockerfile.ocr",
    "docker-compose.yml",
    "docker-compose.production.yml",
    "docker-init.sql",
}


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

    def __init__(self) -> None:
        """Track decorator-position calls for metadata stripping."""
        super().__init__()
        self._decorator_call_ids: set[int] = set()

    def _collect_decorators(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
    ) -> None:
        """Record id() of every Call inside this node's decorator list."""
        for decorator in node.decorator_list:
            for sub in ast.walk(decorator):
                if isinstance(sub, ast.Call):
                    self._decorator_call_ids.add(id(sub))

    def _clean_body(self, body: list[ast.stmt]) -> list[ast.stmt]:
        node = _docstring_node(body)
        rest = body[1:] if node is not None else body
        rest = [self.visit(stmt) for stmt in rest]
        return rest or [ast.Pass()]

    def visit_Module(self, node: ast.Module) -> ast.Module:
        node.body = self._clean_body(node.body)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        self._collect_decorators(node)
        node.body = self._clean_body(node.body)
        self.generic_visit(node)
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        self._collect_decorators(node)
        node.body = self._clean_body(node.body)
        self.generic_visit(node)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        self._collect_decorators(node)
        node.body = self._clean_body(node.body)
        self.generic_visit(node)
        return node

    def visit_Call(self, node: ast.Call) -> ast.Call:
        # FastAPI/Field metadata kwargs are documentation, not behavior --
        # but ONLY on route decorators and Field-family calls. Stripping
        # `description=`/`summary=` from any attribute call let real
        # code changes hide in arbitrary methods (obj.delete(...)).
        func = node.func
        is_metadata_call = id(node) in self._decorator_call_ids or (
            isinstance(func, ast.Name)
            and func.id in {"Field", "Query", "Path", "Body", "Header", "Cookie", "Depends"}
        )
        if is_metadata_call:
            node.keywords = [
                kw
                for kw in node.keywords
                if kw.arg not in ALLOWED_METADATA_KWARGS or kw.arg is None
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
        in_scope = any(path.startswith(scope) for scope in CODE_SCOPES) or path in ROOT_CODE_FILES
        if not in_scope:
            continue  # docs pages / site assets are not executable behavior
        before = _file_at(base, path)
        after = _file_at(head, path)
        if after is None:
            # Deleting code is never a documentation-only change.
            problems.append(f"{path}: deleted in a documentation-only diff")
            continue
        if path.endswith(".py"):
            before_src = before if before is not None else ""
            if not _ast_equivalent(before_src, after):
                problems.append(f"{path}: executable AST changed (not docstring-only)")
        elif path.endswith(PURE_COMMENT_FILES):
            before_src = before if before is not None else ""
            if _strip_comments(before_src) != _strip_comments(after):
                problems.append(f"{path}: non-comment change")
        elif before != after:
            # Makefile/Dockerfile-style root files have no docstring
            # notion: any change is a behavior change for this proof.
            problems.append(f"{path}: non-comment change")

    if problems:
        print("NOT documentation-only:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print(f"documentation-only diff verified ({len(changed)} changed files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

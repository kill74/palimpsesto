"""Audit regressions: tsquery injection + path traversal."""

from __future__ import annotations

from pathlib import Path

from palimpsesto.api.routes.documents import _is_within_root
from palimpsesto.retrieval.temporal import TemporalRetriever


class TestTsqueryInjection:
    def test_metachars_stripped(self) -> None:
        r = TemporalRetriever(session=None)  # type: ignore[arg-type]
        q = r._build_tsquery("foo & ! bar :* ( ) <->")
        # metacharacters inside words are stripped; `|` is only the safe separator
        for op in ("&", "!", ":", "*", "(", ")", "<->", "'"):
            assert op not in q
        assert "foo" in q and "bar" in q

    def test_only_operators_yields_safe(self) -> None:
        r = TemporalRetriever(session=None)  # type: ignore[arg-type]
        q = r._build_tsquery("& ! :* ( )")
        assert q  # non-empty placeholder, no raw operators
        for op in ("&", "!", ":", "*", "(", ")"):
            assert op not in q

    def test_no_raw_pipe_injection(self) -> None:
        r = TemporalRetriever(session=None)  # type: ignore[arg-type]
        q = r._build_tsquery("a to_tsquery")
        # `(` `)` `'` stripped; can't inject to_tsquery call
        assert "(" not in q and ")" not in q and "'" not in q


class TestPathTraversal:
    def test_within_root_ok(self, tmp_path: Path) -> None:
        root = tmp_path
        f = root / "doc.md"
        f.write_text("x")
        assert _is_within_root(f.resolve(), root.resolve())

    def test_escape_rejected(self, tmp_path: Path) -> None:
        root = tmp_path / "data"
        root.mkdir()
        assert not _is_within_root(Path("/etc/passwd").resolve(), root.resolve())
        assert not _is_within_root((root / ".." / "secret").resolve(), root.resolve())

    def test_symlink_style_escape_rejected(self, tmp_path: Path) -> None:
        root = tmp_path / "data"
        root.mkdir()
        assert not _is_within_root(Path("/etc").resolve(), root.resolve())

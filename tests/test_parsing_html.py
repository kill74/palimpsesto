"""Tests for the HTML parser (stdlib ``html.parser``, headings as sections)."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimpsesto.ingest.parsing import ParseError, parse_document, parse_html


def _write(tmp_path: Path, content: str, name: str = "page.html") -> Path:
    """Write ``content`` as UTF-8 HTML under ``tmp_path`` and return its path."""
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def test_headings_start_sections_with_levels_and_preamble(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "<html><body>lead-in<h1>Main</h1><p>first</p><h2>Sub</h2><p>second</p>"
        "<h3>Deep</h3><p>third</p></body></html>",
    )

    result = parse_html(path)

    assert result.metadata["encoding"] == "utf-8"
    assert result.text == "lead-in\n\nMain\n\nfirst\n\nSub\n\nsecond\n\nDeep\n\nthird"
    assert [(s.title, s.level, s.content) for s in result.sections] == [
        ("", 1, "lead-in"),
        ("Main", 1, "first"),
        ("Sub", 2, "second"),
        ("Deep", 3, "third"),
    ]


@pytest.mark.parametrize("tag,level", [("h4", 4), ("h5", 5), ("h6", 6)])
def test_deeper_heading_levels(tmp_path: Path, tag: str, level: int) -> None:
    path = _write(tmp_path, f"<{tag}>Title</{tag}><p>body</p>")

    result = parse_html(path)

    assert result.sections[0].title == "Title"
    assert result.sections[0].level == level
    assert result.sections[0].content == "body"


def test_script_and_style_subtrees_are_excluded(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "<style>p { color: red; }</style><p>visible</p>"
        '<script>var fake = "<p>not real</p>";</script><p>also visible</p>',
    )

    result = parse_html(path)

    assert result.text == "visible\n\nalso visible"
    assert "not real" not in result.text
    assert "color" not in result.text


def test_title_subtree_is_excluded_including_nested_tags(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "<html><head><title>Fake <h1>Nope</h1></title></head>"
        "<body><h1>Real</h1><p>body</p></body></html>",
    )

    result = parse_html(path)

    assert result.text == "Real\n\nbody"
    assert [s.title for s in result.sections] == ["Real"]


def test_entities_are_decoded(tmp_path: Path) -> None:
    path = _write(tmp_path, "<p>Peixe &amp; batata &lt;frito&gt; &#231; &copy; 2024</p>")

    result = parse_html(path)

    assert result.text == "Peixe & batata <frito> ç © 2024"


def test_nested_inline_tags_join_the_enclosing_block(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        '<h1>A <em>very</em> <a href="/x">linked</a> title</h1>'
        "<p>one <b>two <i>three</i></b> <code>four</code></p>",
    )

    result = parse_html(path)

    assert result.sections[0].title == "A very linked title"
    assert result.sections[0].content == "one two three four"


def test_block_containers_split_lines(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "<div><p>in div</p></div><ul><li>item one</li><li>item two</li></ul>"
        "<table><tr><td>a1</td><td>a2</td></tr><tr><td>b1</td><td>b2</td></tr></table>"
        "<blockquote>quoted</blockquote>",
    )

    result = parse_html(path)

    assert result.text == "in div\n\nitem one\n\nitem two\n\na1\n\na2\n\nb1\n\nb2\n\nquoted"
    assert result.sections[0].title == ""
    assert result.sections[0].content == result.text.replace("\n\n", "\n")


def test_line_breaks_become_spaces(tmp_path: Path) -> None:
    path = _write(tmp_path, "<h1>Top<br>heading</h1><p>line<br/>next</p>")

    result = parse_html(path)

    assert result.sections[0].title == "Top heading"
    assert result.sections[0].content == "line next"


def test_malformed_html_is_tolerated(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "</script></h2><p>one<p>two <b>bold<h1>Title</h3><p>after</p><h2>Unclosed",
    )

    result = parse_html(path)

    titles = [s.title for s in result.sections]
    assert titles == ["", "Title", "Unclosed"]
    assert "one" in result.text
    assert "two bold" in result.text
    assert result.text.endswith("Unclosed")


def test_unclosed_heading_at_eof_still_opens_section(tmp_path: Path) -> None:
    path = _write(tmp_path, "<p>pre</p><h2>Draft heading")

    result = parse_html(path)

    assert [(s.title, s.content) for s in result.sections] == [("", "pre"), ("Draft heading", "")]


def test_unclosed_heading_followed_by_heading(tmp_path: Path) -> None:
    path = _write(tmp_path, "<h1>First<h2>Second</h2><p>body</p>")

    result = parse_html(path)

    assert [s.title for s in result.sections] == ["First", "Second"]
    assert result.sections[1].content == "body"


def test_empty_heading_opens_untitled_section(tmp_path: Path) -> None:
    path = _write(tmp_path, "<h1></h1><p>body</p>")

    result = parse_html(path)

    assert result.text == "body"
    assert [(s.title, s.content) for s in result.sections] == [("", "body")]


def test_empty_body_yields_no_text_or_sections(tmp_path: Path) -> None:
    path = _write(tmp_path, "<html><head></head><body>   </body></html>")

    result = parse_html(path)

    assert result.text == ""
    assert result.sections == []


def test_headingless_page_yields_one_untitled_section(tmp_path: Path) -> None:
    path = _write(tmp_path, "<p>only paragraph</p><p>second</p>")

    result = parse_html(path)

    assert result.text == "only paragraph\n\nsecond"
    assert [(s.title, s.content) for s in result.sections] == [("", "only paragraph\nsecond")]


def test_loose_text_without_tags_is_kept(tmp_path: Path) -> None:
    path = _write(tmp_path, "plain text, no markup")

    result = parse_html(path)

    assert result.text == "plain text, no markup"
    assert result.sections[0].content == "plain text, no markup"


def test_utf8_bom_is_tolerated(tmp_path: Path) -> None:
    path = tmp_path / "bom.html"
    path.write_bytes(b"\xef\xbb\xbf<p>com BOM</p>")

    result = parse_html(path)

    assert result.metadata["encoding"] == "utf-8"
    assert result.text == "com BOM"
    assert "\ufeff" not in result.text


def test_cp1252_fallback_for_legacy_portuguese(tmp_path: Path) -> None:
    path = tmp_path / "legacy.htm"
    path.write_bytes("<p>Ação e exceção</p>".encode("cp1252"))

    result = parse_html(path)

    assert result.metadata["encoding"] == "cp1252"
    assert result.text == "Ação e exceção"


def test_parse_document_dispatches_html_suffixes(tmp_path: Path) -> None:
    for name in ("a.html", "b.htm", "C.HTML", "D.HTM"):
        path = _write(tmp_path, "<h1>T</h1><p>x</p>", name=name)
        result = parse_document(path)
        assert result.sections[0].title == "T"


def test_parse_html_missing_file_raises_parse_error(tmp_path: Path) -> None:
    with pytest.raises(ParseError, match="Failed to parse HTML"):
        parse_html(tmp_path / "missing.html")

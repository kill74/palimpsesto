"""Coverage tests for ingest parsing/OCR/chunking branches missed elsewhere.

Hermetic unit tests: pdfplumber pages and pytesseract are faked, DOCX files
are real (python-docx), and the zip-bomb DOCX is a real deflated zip whose
*decompressed* size exceeds the preflight limit while staying tiny on disk.
"""

from __future__ import annotations

import sys
import zipfile
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from palimpsesto.config import settings
from palimpsesto.ingest import ocr as ocr_mod
from palimpsesto.ingest import parsing as parsing_mod
from palimpsesto.ingest.chunking import (
    ChunkingError,
    _split_text,
    chunk_by_fixed_size,
    chunk_by_section,
    chunk_document,
)
from palimpsesto.ingest.ocr import (
    MAX_IMAGE_BYTES,
    OCR_TIMEOUT_SECONDS,
    OcrError,
    OcrUnavailableError,
    TesseractEngine,
    detect_scanned,
    ocr_pages,
)
from palimpsesto.ingest.parsing import (
    ParsedDocument,
    ParseError,
    Section,
    _is_section_header,
    _read_text_fallback,
    page_text_with_provenance,
    parse_docx,
    parse_markdown,
    parse_pdf,
    parse_text,
)

_UNSET: Any = object()


# ---------------------------------------------------------------------------
# Fakes shared by the parsing / OCR tests
# ---------------------------------------------------------------------------


class _ImageBase:
    def __init__(self, data: bytes = b"\x89PNG-fake", save_exc: Exception | None = None) -> None:
        self.data = data
        self.save_exc = save_exc

    def save(self, buffer: BytesIO, format: str = "PNG") -> None:  # noqa: A002 - mirrors PIL
        del format
        if self.save_exc is not None:
            raise self.save_exc
        buffer.write(self.data)


class _ClosableImage(_ImageBase):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.closed = False
        self.close_calls = 0

    def close(self) -> None:
        self.closed = True
        self.close_calls += 1


class _NoCloseImage(_ImageBase):
    """Image without a close attribute at all."""


class _NoneCloseImage(_ImageBase):
    close = None  # non-callable close attribute


class _FakeEngine:
    name = "fake-engine"
    version = "0"

    def __init__(
        self,
        result: tuple[str, float] = ("ocr texto", 0.77),
        exc: Exception | None = None,
    ) -> None:
        self.result = result
        self.exc = exc
        self.calls: list[bytes] = []

    def image_to_text(self, image: bytes) -> tuple[str, float]:
        self.calls.append(image)
        if self.exc is not None:
            raise self.exc
        return self.result


class _FakePage:
    def __init__(
        self,
        text: str | None = "",
        *,
        images: Any = (),
        width: Any = _UNSET,
        height: Any = _UNSET,
        image: Any = None,
        render_exc: Exception | None = None,
    ) -> None:
        self._text = text
        self.images = list(images)
        self._image = image if image is not None else _ClosableImage()
        self._render_exc = render_exc
        self.resolutions: list[int] = []
        if width is not _UNSET:
            self.width = width
        if height is not _UNSET:
            self.height = height

    def extract_text(self) -> str | None:
        return self._text

    def to_image(self, resolution: int = 300) -> Any:
        self.resolutions.append(resolution)
        if self._render_exc is not None:
            raise self._render_exc
        return SimpleNamespace(original=self._image)


class _LenBomb(str):
    """A str whose len() lies, so the PDF char cap trips without huge allocs."""

    def __new__(cls, value: str, fake_len: int) -> _LenBomb:
        obj = super().__new__(cls, value)
        obj._fake_len = fake_len
        return obj

    def __len__(self) -> int:
        return self._fake_len


class _FakePdf:
    def __init__(self, pages: list[Any], metadata: dict[str, Any] | None = None) -> None:
        self.pages = pages
        self.metadata = metadata if metadata is not None else {}

    def __enter__(self) -> _FakePdf:
        return self

    def __exit__(self, *_exc: Any) -> bool:
        return False


def _install_fake_pdf(
    monkeypatch: pytest.MonkeyPatch,
    pages: list[Any],
    metadata: dict[str, Any] | None = None,
) -> _FakePdf:
    pdf = _FakePdf(pages, metadata)
    module = ModuleType("pdfplumber")
    module.open = lambda _path: pdf  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pdfplumber", module)
    return pdf


def _install_broken_pdf(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    module = ModuleType("pdfplumber")

    def _open(_path: Any) -> Any:
        raise exc

    module.open = _open  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pdfplumber", module)


def _enable_ocr(monkeypatch: pytest.MonkeyPatch, engine: Any) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    monkeypatch.setattr(parsing_mod, "_cached_ocr_engine", lambda _lang: engine)


def _write(path: Path, content: str | bytes) -> Path:
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


def _make_docx(
    path: Path,
    build: Callable[[Any], None] | None = None,
    *,
    title: str = "",
    author: str = "",
) -> Path:
    from docx import Document as DocxDocument

    doc = DocxDocument()
    doc.core_properties.title = title
    doc.core_properties.author = author
    if build is not None:
        build(doc)
    doc.save(str(path))
    return path


# ---------------------------------------------------------------------------
# _read_text_fallback / parse_text / parse_markdown encodings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected_text", "expected_encoding"),
    [
        (b"plain ascii", "plain ascii", "utf-8"),
        ("Olá, mündo".encode(), "Olá, mündo", "utf-8"),
        (b"\xef\xbb\xbf# Title\nbody", "# Title\nbody", "utf-8"),
        (b"caf\xe9", "café", "cp1252"),
        (b"\x93quote\x94 caf\xe9", "“quote” café", "cp1252"),
        (b"a\x81b\xff\x81", "a\x81b\xff\x81", "latin-1"),
        (b"\x81", "\x81", "latin-1"),
    ],
)
def test_read_text_fallback_all_decoders(
    tmp_path: Path, raw: bytes, expected_text: str, expected_encoding: str
) -> None:
    path = _write(tmp_path / "f.txt", raw)
    text, encoding = _read_text_fallback(path)
    assert (text, encoding) == (expected_text, expected_encoding)


@pytest.mark.parametrize(
    ("raw", "expected_text", "expected_encoding"),
    [
        (b"caf\xe9 au lait", "café au lait", "cp1252"),
        (b"a\x81b", "a\x81b", "latin-1"),
        (b"\xef\xbb\xbfbom text", "bom text", "utf-8"),
    ],
)
def test_parse_text_encoding_paths(
    tmp_path: Path, raw: bytes, expected_text: str, expected_encoding: str
) -> None:
    path = _write(tmp_path / "f.txt", raw)
    result = parse_text(path)
    assert result.text == expected_text
    assert result.metadata == {"encoding": expected_encoding}
    assert result.sections == []


def test_parse_text_verbatim_and_missing(tmp_path: Path) -> None:
    path = _write(tmp_path / "f.txt", "  keep \n\nspaces  \n")
    assert parse_text(path).text == "  keep \n\nspaces  \n"
    with pytest.raises(ParseError, match="Failed to parse text file"):
        parse_text(tmp_path / "nope.txt")


def test_parse_markdown_bom_detects_heading(tmp_path: Path) -> None:
    path = _write(tmp_path / "f.md", b"\xef\xbb\xbf# Title\nbody")
    result = parse_markdown(path)
    assert result.metadata == {"encoding": "utf-8"}
    assert [s.title for s in result.sections] == ["Title"]
    assert "﻿" not in result.text


def test_parse_markdown_cp1252_and_latin1(tmp_path: Path) -> None:
    cp = _write(tmp_path / "cp.md", b"# T\xedtulo\ncaf\xe9 body")
    result = parse_markdown(cp)
    assert result.metadata == {"encoding": "cp1252"}
    assert result.sections[0].title == "Título"
    assert "café body" in result.text

    latin = _write(tmp_path / "lat.md", b"# T\xedtulo\x81\nbody\x81")
    result = parse_markdown(latin)
    assert result.metadata == {"encoding": "latin-1"}
    assert "\x81" in result.sections[0].title
    assert "\x81" in result.text


def test_parse_markdown_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ParseError, match="Failed to parse Markdown"):
        parse_markdown(tmp_path / "nope.md")


# ---------------------------------------------------------------------------
# _is_section_header — every rule and boundary
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("", False),
        ("ok", False),
        ("ABC", False),  # uppercase but len == 3, not > 3
        ("ABCD", True),
        ("A1B2", True),  # isupper ignores digits
        ("  ABCD  ", True),  # stripped inside
        ("A" * 80, True),  # exactly at the length cap: not > 80
        ("A" * 81, False),  # capped before the uppercase rule
        ("x" * 81, False),
        ("abc: " * 16, False),  # 80 chars, lowercase, trailing space stripped -> colon? no
        ("Nota:", True),
        ("x" * 48 + ":", True),  # len 49 < 50
        ("x" * 49 + ":", False),  # len 50, not < 50
        ("a" * 79 + ":", False),  # len 80 passes cap, colon length rule rejects
        ("1.", False),  # len 2: digit rule needs len > 2
        ("1:", True),  # len 2 falls through to the colon rule
        ("1. Intro", True),
        ("3.1 Scope", True),
        ("1.2.3 Deep", True),
        ("12.34 Item", True),
        ("  2. Item  ", True),
        ("1a. foo", False),  # parts[0] == "1a" is not all digits
        ("9lives.", False),  # parts[0] == "9lives" is not all digits
        ("1abc", False),  # no dot segment at all
        ("2026", False),  # all digits, no dot, no colon
        (".5 Start", False),  # does not start with a digit
        ("uma frase normal qualquer", False),
        ("lowercase header:", True),  # colon rule despite lowercase
    ],
)
def test_is_section_header_all_rules(line: str, expected: bool) -> None:
    assert _is_section_header(line) is expected


# ---------------------------------------------------------------------------
# page_text_with_provenance
# ---------------------------------------------------------------------------


def _ocr_page(
    *,
    width: Any = 612,
    height: Any = 792,
    image: Any = None,
    text: str | None = "",
) -> _FakePage:
    return _FakePage(text, images=[1], width=width, height=height, image=image)


def test_page_native_text_wins_and_engine_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    engine = _FakeEngine()
    page = _FakePage("texto nativo", images=[1], width=612, height=792)
    assert page_text_with_provenance(page, engine) == ("texto nativo", "native", None, None)
    assert engine.calls == []
    assert page.resolutions == []


def test_page_native_whitespace_none_and_no_images(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    engine = _FakeEngine()
    # Whitespace-only native text with no images: returned verbatim, not stripped.
    assert page_text_with_provenance(_FakePage("  \n", images=[]), engine) == (
        "  \n",
        "native",
        None,
        None,
    )
    assert page_text_with_provenance(_FakePage(None, images=[]), engine) == (
        "",
        "native",
        None,
        None,
    )
    assert page_text_with_provenance(_FakePage("", images=[]), engine) == ("", "native", None, None)
    assert engine.calls == []


def test_page_ocr_disabled_by_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    engine = _FakeEngine()
    page = _ocr_page()
    assert page_text_with_provenance(page, engine) == ("", "native", None, None)
    assert engine.calls == []
    assert page.resolutions == []


def test_page_ocr_success_closes_image(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    engine = _FakeEngine(result=("texto ocr", 0.66))
    image = _ClosableImage(b"\x89PNG-ok")
    page = _ocr_page(image=image)
    assert page_text_with_provenance(page, engine) == ("texto ocr", "ocr", 0.66, "fake-engine")
    assert page.resolutions == [300]
    assert engine.calls == [b"\x89PNG-ok"]
    assert image.closed is True
    assert image.close_calls == 1


@pytest.mark.parametrize(
    ("width", "height"),
    [
        (_UNSET, _UNSET),  # attributes missing entirely
        ("612", None),  # non-numeric dimensions skip the pixel guard
        (None, 792),
        (0, 0),
        (2400, 1200),  # exactly _MAX_OCR_PIXELS at 300 DPI: not over the cap
    ],
)
def test_page_ocr_pixel_guard_passes(
    monkeypatch: pytest.MonkeyPatch, width: Any, height: Any
) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    engine = _FakeEngine()
    page = _ocr_page(width=width, height=height)
    text, source, _conf, _name = page_text_with_provenance(page, engine)
    assert (text, source) == ("ocr texto", "ocr")
    assert engine.calls


@pytest.mark.parametrize(
    ("width", "height"),
    [
        (100_000, 100_000),  # finite but far over the pixel cap
        (float("inf"), 10),
        (10, float("inf")),
        (float("nan"), 10),
        (10, float("nan")),
    ],
)
def test_page_ocr_pixel_guard_rejects_before_render(
    monkeypatch: pytest.MonkeyPatch, width: float, height: float
) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    engine = _FakeEngine()
    image = _ClosableImage()
    page = _ocr_page(width=width, height=height, image=image)
    with pytest.raises(ParseError, match="page image too large"):
        page_text_with_provenance(page, engine)
    assert page.resolutions == []  # no render attempted
    assert engine.calls == []
    assert image.closed is False


def test_page_ocr_image_too_large(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    monkeypatch.setattr(ocr_mod, "MAX_IMAGE_BYTES", 4)
    engine = _FakeEngine()
    image = _ClosableImage(b"12345")
    page = _ocr_page(image=image)
    with pytest.raises(ParseError, match="page image too large"):
        page_text_with_provenance(page, engine)
    assert engine.calls == []  # size checked before the engine call
    assert image.closed is True


@pytest.mark.parametrize("ocr_text", ["", "   ", " \n\t "])
def test_page_ocr_empty_text_rejected(monkeypatch: pytest.MonkeyPatch, ocr_text: str) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    engine = _FakeEngine(result=(ocr_text, 0.9))
    with pytest.raises(ParseError, match="empty text"):
        page_text_with_provenance(_ocr_page(), engine)


def test_page_engine_ocr_error_becomes_parse_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    boom = OcrError("engine down")
    engine = _FakeEngine(exc=boom)
    with pytest.raises(ParseError, match="ocr_failed: engine down") as exc_info:
        page_text_with_provenance(_ocr_page(), engine)
    assert exc_info.value.__cause__ is boom


def test_page_engine_non_ocr_error_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    image = _ClosableImage()
    engine = _FakeEngine(exc=ValueError("subprocess exploded"))
    with pytest.raises(ValueError, match="subprocess exploded"):
        page_text_with_provenance(_ocr_page(image=image), engine)
    assert image.closed is True


def test_page_render_error_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    page = _FakePage("", images=[1], width=10, height=10, render_exc=RuntimeError("render boom"))
    with pytest.raises(RuntimeError, match="render boom"):
        page_text_with_provenance(page, _FakeEngine())


def test_page_image_save_error_propagates_and_still_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    image = _ClosableImage(save_exc=RuntimeError("save boom"))
    with pytest.raises(RuntimeError, match="save boom"):
        page_text_with_provenance(_ocr_page(image=image), _FakeEngine())
    assert image.closed is True  # finally-block close runs even when save raises


@pytest.mark.parametrize("image", [_NoCloseImage(b"img"), _NoneCloseImage(b"img")])
def test_page_ocr_image_without_callable_close(monkeypatch: pytest.MonkeyPatch, image: Any) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    assert page_text_with_provenance(_ocr_page(image=image), _FakeEngine())[1] == "ocr"


def test_page_default_engine_uses_cache_with_settings_lang(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)
    seen: list[str] = []
    engine = _FakeEngine()

    def _cached(lang: str) -> Any:
        seen.append(lang)
        return engine

    monkeypatch.setattr(parsing_mod, "_cached_ocr_engine", _cached)
    text, source, _conf, name = page_text_with_provenance(_ocr_page())
    assert (text, source, name) == ("ocr texto", "ocr", "fake-engine")
    assert seen == [settings.ocr_lang]


# ---------------------------------------------------------------------------
# _cached_ocr_engine
# ---------------------------------------------------------------------------


def test_cached_ocr_engine_builds_once_per_language(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parsing_mod, "_OCR_ENGINE_CACHE", {})
    built: list[str] = []

    class _Builder:
        def __init__(self, lang: str = "por") -> None:
            built.append(lang)
            self.lang = lang

    monkeypatch.setattr(ocr_mod, "TesseractEngine", _Builder)
    first = parsing_mod._cached_ocr_engine("zz-a")
    second = parsing_mod._cached_ocr_engine("zz-a")
    other = parsing_mod._cached_ocr_engine("zz-b")
    assert first is second
    assert other is not first
    assert built == ["zz-a", "zz-b"]
    assert set(parsing_mod._OCR_ENGINE_CACHE) == {"zz-a", "zz-b"}


def test_cached_ocr_engine_failure_is_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parsing_mod, "_OCR_ENGINE_CACHE", {})
    state = {"fail": True}
    built: list[str] = []

    class _Flaky:
        def __init__(self, lang: str = "por") -> None:
            if state["fail"]:
                raise RuntimeError("tesseract missing")
            built.append(lang)

    monkeypatch.setattr(ocr_mod, "TesseractEngine", _Flaky)
    with pytest.raises(RuntimeError, match="tesseract missing"):
        parsing_mod._cached_ocr_engine("zz-flaky")
    assert parsing_mod._OCR_ENGINE_CACHE == {}
    state["fail"] = False
    engine = parsing_mod._cached_ocr_engine("zz-flaky")
    assert parsing_mod._cached_ocr_engine("zz-flaky") is engine
    assert built == ["zz-flaky"]


# ---------------------------------------------------------------------------
# parse_pdf
# ---------------------------------------------------------------------------


def test_parse_pdf_page_cap_exceeded(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = [_FakePage("x")] * 20_001
    _install_fake_pdf(monkeypatch, pages, {"Title": "T"})
    with pytest.raises(ParseError, match="pdf page count 20001 exceeds limit 20000"):
        parse_pdf(Path("big.pdf"))


def test_parse_pdf_at_page_cap_with_empty_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    pages = [_FakePage("")] * 20_000
    _install_fake_pdf(monkeypatch, pages)
    result = parse_pdf(Path("big.pdf"))
    assert result.text == ""
    assert result.sections == []
    assert result.metadata["num_pages"] == 20_000


def test_parse_pdf_char_cap_and_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    monkeypatch.setattr(settings, "max_ingest_bytes", 1)  # floor: 100M chars
    # Exactly at the cap passes (the comparison is strictly greater-than),
    # even though the underlying string is one character long.
    _install_fake_pdf(monkeypatch, [_FakePage(_LenBomb("x", 100_000_000))])
    result = parse_pdf(Path("a.pdf"))
    assert result.text == "x"

    _install_fake_pdf(monkeypatch, [_FakePage(_LenBomb("x", 100_000_001))])
    with pytest.raises(ParseError, match="extracted text exceeds limit"):
        parse_pdf(Path("a.pdf"))


def test_parse_pdf_char_cap_is_cumulative(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    monkeypatch.setattr(settings, "max_ingest_bytes", 1)
    pages = [_FakePage(_LenBomb("x", 60_000_000)), _FakePage(_LenBomb("y", 60_000_000))]
    _install_fake_pdf(monkeypatch, pages)
    with pytest.raises(ParseError, match="extracted text exceeds limit"):
        parse_pdf(Path("a.pdf"))


def test_parse_pdf_ocr_page_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _FakeEngine(result=("ocr body line", 0.8))
    _enable_ocr(monkeypatch, engine)
    page = _FakePage("", images=[1], width=10, height=10, image=_NoCloseImage())
    _install_fake_pdf(monkeypatch, [page] * 51)
    with pytest.raises(ParseError, match=r"ocr page cap exceeded \(50 pages\)"):
        parse_pdf(Path("scan.pdf"))
    assert len(engine.calls) == 51


def test_parse_pdf_at_ocr_page_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _FakeEngine(result=("ocr body line", 0.8))
    _enable_ocr(monkeypatch, engine)
    page = _FakePage("", images=[1], width=10, height=10, image=_NoCloseImage())
    _install_fake_pdf(monkeypatch, [page] * 50, {"Title": "Scanned"})
    result = parse_pdf(Path("scan.pdf"))
    assert result.text.count("ocr body line") == 50
    assert len(result.sections) == 1
    section = result.sections[0]
    assert section.title == ""
    assert section.text_source == "ocr"
    assert section.page == 1
    assert section.content.split("\n") == ["ocr body line"] * 50


def test_parse_pdf_zero_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pdf(monkeypatch, [], {"Title": "Empty", "Author": "Ann"})
    result = parse_pdf(Path("empty.pdf"))
    assert result.text == ""
    assert result.sections == []
    assert result.metadata == {"num_pages": 0, "title": "Empty", "author": "Ann"}


def test_parse_pdf_metadata_none_title_author(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pdf(monkeypatch, [_FakePage("body line")], {})
    result = parse_pdf(Path("a.pdf"))
    assert result.metadata == {"num_pages": 1, "title": None, "author": None}


def test_parse_pdf_open_failure_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_broken_pdf(monkeypatch, RuntimeError("corrupt pdf"))
    with pytest.raises(ParseError, match="Failed to parse PDF: corrupt pdf"):
        parse_pdf(Path("bad.pdf"))


def test_parse_pdf_empty_and_none_pages_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    pages = [_FakePage(""), _FakePage(None), _FakePage("real body line"), _FakePage("")]
    _install_fake_pdf(monkeypatch, pages)
    result = parse_pdf(Path("a.pdf"))
    assert result.text == "real body line"
    assert len(result.sections) == 1
    assert result.sections[0].title == ""
    assert result.sections[0].content == "real body line"
    assert result.sections[0].page == 3


def test_parse_pdf_all_pages_empty_yields_no_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    _install_fake_pdf(monkeypatch, [_FakePage(""), _FakePage(None)])
    result = parse_pdf(Path("a.pdf"))
    assert result.text == ""
    assert result.sections == []


def test_parse_pdf_blank_lines_skipped_in_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    _install_fake_pdf(monkeypatch, [_FakePage("first line\n\n\nsecond line\n")])
    result = parse_pdf(Path("a.pdf"))
    assert result.text == "first line\n\n\nsecond line\n"
    assert [s.content for s in result.sections] == ["first line\nsecond line"]


def test_parse_pdf_preamble_and_multiple_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    text = "preamble line\nFIRST HEADER\nbody one\nSECOND HEADER\nbody two"
    _install_fake_pdf(monkeypatch, [_FakePage(text)])
    result = parse_pdf(Path("a.pdf"))
    assert [(s.title, s.content, s.page) for s in result.sections] == [
        ("", "preamble line", 1),
        ("FIRST HEADER", "body one", 1),
        ("SECOND HEADER", "body two", 1),
    ]


def test_parse_pdf_headingless_and_heading_only_trailing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    _install_fake_pdf(monkeypatch, [_FakePage("just body\nmore body")])
    result = parse_pdf(Path("a.pdf"))
    assert [(s.title, s.content) for s in result.sections] == [("", "just body\nmore body")]

    _install_fake_pdf(monkeypatch, [_FakePage("ONLY HEADER")])
    result = parse_pdf(Path("a.pdf"))
    assert [(s.title, s.content) for s in result.sections] == [("ONLY HEADER", "")]


def test_parse_pdf_flushed_section_keeps_start_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", False)
    pages = [_FakePage("preamble body"), _FakePage("LATER HEADER\nlater body")]
    _install_fake_pdf(monkeypatch, pages)
    result = parse_pdf(Path("a.pdf"))
    assert [(s.title, s.page) for s in result.sections] == [("", 1), ("LATER HEADER", 2)]


def test_parse_pdf_provenance_change_flushes(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _FakeEngine(result=("ocr body line", 0.6))
    _enable_ocr(monkeypatch, engine)
    pages = [
        _FakePage("native body line"),
        _FakePage("", images=[1], width=10, height=10, image=_NoCloseImage()),
        _FakePage("native again line"),
    ]
    _install_fake_pdf(monkeypatch, pages)
    result = parse_pdf(Path("a.pdf"))
    assert [(s.content, s.page, s.text_source) for s in result.sections] == [
        ("native body line", 1, "native"),
        ("ocr body line", 2, "ocr"),
        ("native again line", 3, "native"),
    ]
    ocr_section = result.sections[1]
    assert ocr_section.ocr_confidence == 0.6
    assert ocr_section.ocr_engine == "fake-engine"
    assert result.sections[0].ocr_confidence is None


def test_parse_pdf_provenance_change_without_content_does_not_flush(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeEngine(result=("ocr body line", 0.6))
    _enable_ocr(monkeypatch, engine)
    pages = [
        _FakePage("NATIVE HEADER"),  # header only: no content lines yet
        _FakePage("", images=[1], width=10, height=10, image=_NoCloseImage()),
    ]
    _install_fake_pdf(monkeypatch, pages)
    result = parse_pdf(Path("a.pdf"))
    assert [s.title for s in result.sections] == ["NATIVE HEADER"]


def test_parse_pdf_native_page_with_images_never_calls_ocr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ocr_enabled", True)

    def _boom(_lang: str) -> Any:
        raise AssertionError("OCR engine must not be built for native text")

    monkeypatch.setattr(parsing_mod, "_cached_ocr_engine", _boom)
    pages = [_FakePage("native text here", images=[1], width=612, height=792)]
    _install_fake_pdf(monkeypatch, pages)
    result = parse_pdf(Path("a.pdf"))
    assert result.sections[0].text_source == "native"


def test_parse_pdf_ocr_failure_is_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _FakeEngine(exc=OcrError("engine down"))
    _enable_ocr(monkeypatch, engine)
    pages = [_FakePage("", images=[1], width=10, height=10, image=_NoCloseImage())]
    _install_fake_pdf(monkeypatch, pages)
    with pytest.raises(ParseError, match="Failed to parse PDF: ocr_failed: engine down"):
        parse_pdf(Path("scan.pdf"))


# ---------------------------------------------------------------------------
# parse_docx
# ---------------------------------------------------------------------------


def test_parse_docx_preamble_headings_and_trailing(tmp_path: Path) -> None:
    def build(doc: Any) -> None:
        doc.add_paragraph("preamble text")
        doc.add_heading("Alpha", level=1)
        doc.add_paragraph("alpha body")
        doc.add_heading("Beta", level=2)
        doc.add_paragraph("beta body")
        doc.add_heading("Gamma", level=3)
        doc.add_paragraph("gamma body")

    path = _make_docx(tmp_path / "a.docx", build)
    result = parse_docx(path)
    assert [(s.title, s.content, s.level, s.page) for s in result.sections] == [
        ("", "preamble text", 1, None),
        ("Alpha", "alpha body", 1, None),
        ("Beta", "beta body", 1, None),
        ("Gamma", "gamma body", 1, None),
    ]
    assert result.text == (
        "preamble text\n\nAlpha\n\nalpha body\n\nBeta\n\nbeta body\n\nGamma\n\ngamma body"
    )
    assert all(s.text_source == "native" for s in result.sections)


def test_parse_docx_headingless_yields_no_sections(tmp_path: Path) -> None:
    def build(doc: Any) -> None:
        doc.add_paragraph("one")
        doc.add_paragraph("two")

    result = parse_docx(_make_docx(tmp_path / "a.docx", build))
    assert result.text == "one\n\ntwo"
    assert result.sections == []
    assert result.metadata == {}


@pytest.mark.parametrize(
    ("title", "author", "expected"),
    [
        ("My Title", "", {"title": "My Title"}),
        ("", "Ann Author", {"author": "Ann Author"}),
        ("T", "A", {"title": "T", "author": "A"}),
        ("", "", {}),
    ],
)
def test_parse_docx_metadata_variants(
    tmp_path: Path, title: str, author: str, expected: dict[str, str]
) -> None:
    path = _make_docx(
        tmp_path / "a.docx", lambda d: d.add_paragraph("x"), title=title, author=author
    )
    assert parse_docx(path).metadata == expected


def test_parse_docx_empty_and_heading_only(tmp_path: Path) -> None:
    empty = parse_docx(_make_docx(tmp_path / "empty.docx"))
    assert (empty.text, empty.sections, empty.metadata) == ("", [], {})

    def build(doc: Any) -> None:
        doc.add_heading("Lonely", level=1)

    heading_only = parse_docx(_make_docx(tmp_path / "h.docx", build))
    assert [(s.title, s.content) for s in heading_only.sections] == [("Lonely", "")]


def test_parse_docx_empty_paragraphs_skipped(tmp_path: Path) -> None:
    def build(doc: Any) -> None:
        doc.add_heading("H", level=1)
        doc.add_paragraph("")
        doc.add_paragraph("body one")
        doc.add_paragraph("")
        doc.add_paragraph("body two")

    result = parse_docx(_make_docx(tmp_path / "a.docx", build))
    assert [(s.title, s.content) for s in result.sections] == [("H", "body one\nbody two")]
    assert result.text == "H\n\nbody one\n\nbody two"


def test_parse_docx_nested_tables_and_empty_rows(tmp_path: Path) -> None:
    def build(doc: Any) -> None:
        doc.add_heading("Data", level=1)
        table = doc.add_table(rows=3, cols=2)
        # Row 0 intentionally left completely empty.
        main = table.cell(1, 0)
        main.text = "A"
        nested1 = main.add_table(2, 2)
        # Nested row 0 intentionally empty; row 1 carries content and a
        # third-level nested table (recursion through _cell_text).
        nested1.cell(1, 0).text = "N1"
        deep = nested1.cell(1, 0).add_table(1, 1)
        deep.cell(0, 0).text = "deep"
        nested1.cell(1, 1).text = "N2"
        nested2 = main.add_table(1, 2)
        nested2.cell(0, 0).text = "M1"
        table.cell(1, 1).text = "B"
        # Row 2 intentionally left completely empty.
        doc.add_paragraph("after table")

    result = parse_docx(_make_docx(tmp_path / "t.docx", build))
    expected_line = "A N1 deep | N2 M1 | B"
    assert result.text == f"Data\n\n{expected_line}\n\nafter table"
    assert [(s.title, s.content) for s in result.sections] == [
        ("Data", f"{expected_line}\nafter table")
    ]


def test_parse_docx_table_before_first_heading_is_preamble(tmp_path: Path) -> None:
    def build(doc: Any) -> None:
        table = doc.add_table(rows=1, cols=1)
        table.cell(0, 0).text = "cell text"
        doc.add_heading("Next", level=1)
        doc.add_paragraph("body")

    result = parse_docx(_make_docx(tmp_path / "t.docx", build))
    assert [(s.title, s.content) for s in result.sections] == [
        ("", "cell text"),
        ("Next", "body"),
    ]


@pytest.mark.parametrize("raw", [b"this is not a zip", b""])
def test_parse_docx_bad_zip(tmp_path: Path, raw: bytes) -> None:
    path = _write(tmp_path / "bad.docx", raw)
    with pytest.raises(ParseError, match="Failed to parse DOCX"):
        parse_docx(path)


def test_parse_docx_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ParseError, match="Failed to parse DOCX"):
        parse_docx(tmp_path / "nope.docx")


def test_parse_docx_zip_bomb_preflight(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "max_ingest_bytes", 1)  # floor: 64 MiB decompressed
    path = tmp_path / "bomb.docx"
    chunk = b"\x00" * (1024 * 1024)
    with (
        zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf,
        zf.open("word/document.xml", "w") as entry,
    ):
        for _ in range(65):  # 65 MiB decompressed, a few KiB compressed
            entry.write(chunk)
    assert path.stat().st_size < 1024 * 1024  # the bomb really is compressed-small
    with pytest.raises(ParseError, match="decompressed size .* exceeds limit 67108864"):
        parse_docx(path)


def test_parse_docx_body_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _make_docx(tmp_path / "a.docx", lambda d: d.add_paragraph("x"))

    class _FakeDoc:
        core_properties = SimpleNamespace(title=None, author=None)
        element = SimpleNamespace(body=None)
        styles: list = []

    monkeypatch.setattr("docx.Document", lambda _path: _FakeDoc())
    result = parse_docx(path)
    assert (result.text, result.sections, result.metadata) == ("", [], {})


def test_parse_docx_undefined_style_id_falls_back_to_python_docx(tmp_path: Path) -> None:
    """A pStyle val with no matching style definition resolves via para.style."""
    from docx.oxml.ns import qn

    def build(doc: Any) -> None:
        doc.add_heading("Intro", level=1)
        para = doc.add_paragraph("body text")
        para.style = "Heading 1"
        pstyle = para._p.get_or_add_pPr().find(qn("w:pStyle"))
        assert pstyle is not None
        pstyle.set(qn("w:val"), "NoSuchStyleXYZ")

    result = parse_docx(_make_docx(tmp_path / "undef.docx", build))
    assert [(s.title, s.content) for s in result.sections] == [("Intro", "body text")]


def test_parse_docx_style_without_style_id_is_tolerated(tmp_path: Path) -> None:
    """Styles lacking w:styleId are skipped by the fast-path style index."""
    from docx.oxml.ns import qn

    def build(doc: Any) -> None:
        doc.add_heading("Intro", level=1)
        doc.add_paragraph("body text")
        for style in doc.styles:
            key = qn("w:styleId")
            if key in style.element.attrib:
                del style.element.attrib[key]
                break

    result = parse_docx(_make_docx(tmp_path / "noid.docx", build))
    assert [(s.title, s.content) for s in result.sections] == [("Intro", "body text")]


# ---------------------------------------------------------------------------
# parse_markdown structure and fences
# ---------------------------------------------------------------------------


def _md(tmp_path: Path, lines: list[str], name: str = "f.md") -> Path:
    return _write(tmp_path / name, "\n".join(lines))


def test_markdown_preamble_flushed_by_hash_heading(tmp_path: Path) -> None:
    result = parse_markdown(_md(tmp_path, ["pre", "# Top", "top body", "# Next", "next body"]))
    assert [(s.title, s.content, s.level) for s in result.sections] == [
        ("", "pre", 1),
        ("Top", "top body", 1),
        ("Next", "next body", 1),
    ]


def test_markdown_preamble_flushed_by_double_hash(tmp_path: Path) -> None:
    result = parse_markdown(_md(tmp_path, ["pre", "## Sub", "sub body", "### Deep", "deep body"]))
    assert [(s.title, s.content, s.level) for s in result.sections] == [
        ("", "pre", 1),
        ("Sub", "sub body", 2),
        ("Deep", "deep body", 3),
    ]


def test_markdown_preamble_flushed_by_triple_hash(tmp_path: Path) -> None:
    result = parse_markdown(_md(tmp_path, ["pre", "### Deep", "deep body", "# Top", "top body"]))
    assert [(s.title, s.content, s.level) for s in result.sections] == [
        ("", "pre", 1),
        ("Deep", "deep body", 3),
        ("Top", "top body", 1),
    ]


@pytest.mark.parametrize(
    ("heading", "level"),
    [("## Sub First", 2), ("### Deep First", 3)],
)
def test_markdown_sub_heading_as_first_line_has_no_preamble(
    tmp_path: Path, heading: str, level: int
) -> None:
    result = parse_markdown(_md(tmp_path, [heading, "body"]))
    assert [(s.title, s.content, s.level) for s in result.sections] == [
        (heading[3:].strip() if level == 2 else heading[4:].strip(), "body", level)
    ]


def test_markdown_all_levels_flush_previous(tmp_path: Path) -> None:
    lines = [
        "# One",
        "one body",
        "## Two",
        "two body",
        "### Three",
        "three body",
        "# One Again",
        "again body",
    ]
    result = parse_markdown(_md(tmp_path, lines))
    assert [(s.title, s.level) for s in result.sections] == [
        ("One", 1),
        ("Two", 2),
        ("Three", 3),
        ("One Again", 1),
    ]
    assert result.sections[1].content == "two body"


def test_markdown_headingless_and_non_heading_hashes(tmp_path: Path) -> None:
    result = parse_markdown(_md(tmp_path, ["#### Four", "#NoSpace", "  # Indented", "plain"]))
    assert len(result.sections) == 1
    assert result.sections[0].title == ""
    # Non-heading lines are kept verbatim (indentation included).
    assert result.sections[0].content == "#### Four\n#NoSpace\n  # Indented\nplain"


def test_markdown_heading_title_is_stripped(tmp_path: Path) -> None:
    result = parse_markdown(_md(tmp_path, ["#   Spaced Title   ", "body"]))
    assert result.sections[0].title == "Spaced Title"
    assert result.text.startswith("Spaced Title")


def test_markdown_fence_hides_headings_and_blank_lines(tmp_path: Path) -> None:
    lines = [
        "# Title",
        "intro",
        "```python",
        "# code heading ignored",
        'print("hi")',
        "",
        "still code",
        "```",
        "## After",
        "after body",
    ]
    result = parse_markdown(_md(tmp_path, lines))
    assert [s.title for s in result.sections] == ["Title", "After"]
    title_section = result.sections[0]
    assert "# code heading ignored" in title_section.content
    assert 'print("hi")' in title_section.content
    # The blank line inside the fence is not kept as an (empty) line.
    assert "still code" in title_section.content
    assert "\n\nstill" not in title_section.content


def test_markdown_shorter_fence_does_not_close_longer_block(tmp_path: Path) -> None:
    lines = [
        "# T",
        "````",
        "```",
        "still code",
        "````",
        "body after",
        "# Next",
        "next body",
    ]
    result = parse_markdown(_md(tmp_path, lines))
    # If the 3-backtick line wrongly closed the block, the 4-backtick line
    # would reopen one and "# Next" would be swallowed as code.
    assert [s.title for s in result.sections] == ["T", "Next"]
    assert "still code" in result.sections[0].content


def test_markdown_other_fence_char_and_longer_close(tmp_path: Path) -> None:
    lines = [
        "# T",
        "```",
        "~~~",
        "# inside",
        "````",  # a longer run of the same char closes the block
        "# Next",
        "next body",
    ]
    result = parse_markdown(_md(tmp_path, lines))
    assert [s.title for s in result.sections] == ["T", "Next"]
    assert "# inside" in result.sections[0].content


def test_markdown_tilde_fence(tmp_path: Path) -> None:
    lines = ["# T", "~~~", "# hidden", "~~~", "body"]
    result = parse_markdown(_md(tmp_path, lines))
    assert [s.title for s in result.sections] == ["T"]
    assert result.sections[0].content == "~~~\n# hidden\n~~~\nbody"


def test_markdown_unclosed_fence_swallows_rest(tmp_path: Path) -> None:
    lines = ["# T", "```", "code", "# Hidden", "more code"]
    result = parse_markdown(_md(tmp_path, lines))
    assert [s.title for s in result.sections] == ["T"]
    assert result.sections[0].content == "```\ncode\n# Hidden\nmore code"


def test_markdown_fence_before_first_heading_is_preamble(tmp_path: Path) -> None:
    lines = ["```", "code line", "```", "# H", "body"]
    result = parse_markdown(_md(tmp_path, lines))
    assert [(s.title, s.content) for s in result.sections] == [
        ("", "```\ncode line\n```"),
        ("H", "body"),
    ]


def test_parse_document_suffix_dispatch(tmp_path: Path) -> None:
    upper_txt = _write(tmp_path / "A.TXT", "upper text")
    assert parsing_mod.parse_document(upper_txt).text == "upper text"
    text_suffix = _write(tmp_path / "b.text", "text suffix")
    assert parsing_mod.parse_document(text_suffix).text == "text suffix"
    upper_md = _write(tmp_path / "C.MD", "# Head\nbody")
    assert parsing_mod.parse_document(upper_md).sections[0].title == "Head"


# ---------------------------------------------------------------------------
# ocr.py — TesseractEngine with a faked pytesseract
# ---------------------------------------------------------------------------


def _install_fake_pytesseract(
    monkeypatch: pytest.MonkeyPatch,
    data: dict[str, Any] | None = None,
    *,
    version: Any = "5.3.1",
    version_exc: Exception | None = None,
    data_exc: Exception | None = None,
) -> ModuleType:
    module = ModuleType("pytesseract")
    module.Output = SimpleNamespace(DICT="DICT")  # type: ignore[attr-defined]
    calls: list[dict[str, Any]] = []
    module.calls = calls  # type: ignore[attr-defined]

    def _get_version() -> Any:
        if version_exc is not None:
            raise version_exc
        return version

    def _image_to_data(image: Any, lang: str = "", output_type: Any = None, **kwargs: Any) -> Any:
        calls.append({"image": image, "lang": lang, "output_type": output_type, **kwargs})
        if data_exc is not None:
            raise data_exc
        return data if data is not None else {}

    module.get_tesseract_version = _get_version  # type: ignore[attr-defined]
    module.image_to_data = _image_to_data  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pytesseract", module)
    return module


def _png_bytes() -> bytes:
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (2, 2), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def test_tesseract_engine_construction(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pytesseract(monkeypatch)
    engine = TesseractEngine()
    assert engine.name == "tesseract"
    assert engine.version == "5.3.1"
    assert engine.lang == "por"

    _install_fake_pytesseract(monkeypatch, version=(5, 3))
    engine = TesseractEngine(lang="eng")
    assert engine.version == "(5, 3)"  # str() conversion of the probe result
    assert engine.lang == "eng"


def test_tesseract_engine_version_probe_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pytesseract(monkeypatch, version_exc=RuntimeError("binary missing"))
    with pytest.raises(OcrUnavailableError, match="tesseract binary unavailable: binary missing"):
        TesseractEngine()
    assert issubclass(OcrUnavailableError, OcrError)


def test_tesseract_image_to_text_words_and_confidences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("PIL")
    fake = _install_fake_pytesseract(
        monkeypatch,
        data={
            "text": ["hello", "", "   ", "world", "42"],
            "conf": ["90", -1, "abc", None, 50.0, "bad", 100],
        },
    )
    engine = TesseractEngine(lang="eng")
    text, confidence = engine.image_to_text(_png_bytes())
    assert text == "hello world 42"
    # Usable confidences: 90, 50.0, 100 (scaled) -> mean (0.9+0.5+1.0)/3.
    assert confidence == pytest.approx(0.8)
    call = fake.calls[0]  # type: ignore[attr-defined]
    assert call["lang"] == "eng"
    assert call["output_type"] == "DICT"
    assert call["timeout"] == OCR_TIMEOUT_SECONDS


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({}, ("", 0.0)),
        ({"text": [], "conf": []}, ("", 0.0)),
        ({"text": ["hi"], "conf": []}, ("hi", 0.0)),
        ({"text": ["hi"], "conf": ["-5", "bad", None]}, ("hi", 0.0)),
        ({"text": ["", " "], "conf": ["80"]}, ("", 0.8)),
        ({"conf": [25]}, ("", 0.25)),
        ({"text": ["only text"]}, ("only text", 0.0)),
    ],
)
def test_tesseract_image_to_text_edge_data(
    monkeypatch: pytest.MonkeyPatch, data: dict[str, Any], expected: tuple[str, float]
) -> None:
    pytest.importorskip("PIL")
    _install_fake_pytesseract(monkeypatch, data=data)
    engine = TesseractEngine()
    text, confidence = engine.image_to_text(_png_bytes())
    assert text == expected[0]
    assert confidence == pytest.approx(expected[1])


def test_tesseract_image_to_text_timeout_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("PIL")
    _install_fake_pytesseract(monkeypatch, data_exc=TimeoutError("timed out"))
    engine = TesseractEngine()
    with pytest.raises(TimeoutError, match="timed out"):
        engine.image_to_text(_png_bytes())


def test_tesseract_image_to_text_bad_image_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    pil = pytest.importorskip("PIL")
    _install_fake_pytesseract(monkeypatch, data={"text": ["x"], "conf": [100]})
    engine = TesseractEngine()
    with pytest.raises(pil.UnidentifiedImageError):
        engine.image_to_text(b"this is not an image")


@pytest.mark.parametrize(
    ("native_text", "has_images", "expected"),
    [
        ("", True, True),
        ("x" * 19, True, True),
        ("x" * 20, True, False),  # boundary: < 20 stripped chars
        ("  " + "x" * 19 + "  ", True, True),
        ("  " + "x" * 20 + "  ", True, False),
        ("x" * 100, True, False),
        ("x" * 100, False, False),
        ("", False, False),
    ],
)
def test_detect_scanned_boundaries(native_text: str, has_images: bool, expected: bool) -> None:
    assert detect_scanned(native_text, has_images) is expected


# ---------------------------------------------------------------------------
# ocr.py — ocr_pages policy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("image", [None, b"", "", 123, ["not-bytes"]])
def test_ocr_pages_rejects_missing_or_non_bytes_image(image: Any) -> None:
    engine = _FakeEngine()
    with pytest.raises(OcrError, match="no image for page 7"):
        ocr_pages(lambda _p: image, engine, [7])
    assert engine.calls == []


def test_ocr_pages_accepts_bytearray_and_preserves_order() -> None:
    engine = _FakeEngine(result=("texto", 0.9))
    rendered: list[int] = []

    def render(page: int) -> bytearray:
        rendered.append(page)
        return bytearray(b"img-bytes")

    pages = ocr_pages(render, engine, [3, 1, 2])
    assert [p.page for p in pages] == [3, 1, 2]
    assert rendered == [3, 1, 2]
    assert all(isinstance(call, bytes) for call in engine.calls)


def test_ocr_pages_engine_ocr_error_propagates_unchanged() -> None:
    sentinel = OcrError("engine said no")
    engine = _FakeEngine(exc=sentinel)
    with pytest.raises(OcrError) as exc_info:
        ocr_pages(lambda _p: b"img", engine, [4])
    assert exc_info.value is sentinel


def test_ocr_pages_engine_error_wrapped_with_page_number() -> None:
    engine = _FakeEngine(exc=ValueError("kaboom"))
    with pytest.raises(OcrError, match="ocr_failed on page 7: kaboom"):
        ocr_pages(lambda _p: b"img", engine, [7])


def test_ocr_pages_render_error_propagates_unwrapped() -> None:
    def render(_page: int) -> bytes:
        raise RuntimeError("render exploded")

    with pytest.raises(RuntimeError, match="render exploded"):
        ocr_pages(render, _FakeEngine(), [1])


def test_ocr_pages_default_cap_checked_before_render() -> None:
    rendered: list[int] = []

    def render(page: int) -> bytes:
        rendered.append(page)
        return b"img"

    with pytest.raises(OcrError, match="too many pages to OCR: 51 > 50"):
        ocr_pages(render, _FakeEngine(), list(range(51)))
    assert rendered == []


def test_ocr_pages_at_cap_and_low_confidence_boundary() -> None:
    engine = _FakeEngine(result=("texto", 0.5))
    pages = ocr_pages(lambda _p: b"img", engine, [1, 2], max_pages=2, min_confidence=0.5)
    assert len(pages) == 2
    assert all(not p.low_confidence for p in pages)  # == threshold is not low

    engine = _FakeEngine(result=("texto", 0.499))
    pages = ocr_pages(lambda _p: b"img", engine, [1], min_confidence=0.5)
    assert pages[0].low_confidence is True


def test_ocr_pages_oversized_bytearray_reports_page() -> None:
    big = bytearray(b"x" * (MAX_IMAGE_BYTES + 1))
    with pytest.raises(OcrError, match="page 9 image too large"):
        ocr_pages(lambda _p: big, _FakeEngine(), [9])


# ---------------------------------------------------------------------------
# chunking.py — validation, clamps, whitespace/empty slices
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("size", [0, -1, -512])
def test_chunk_document_rejects_non_positive_size(size: int) -> None:
    with pytest.raises(ChunkingError, match="chunk_size must be positive"):
        chunk_document(ParsedDocument(text="x"), chunk_size=size)


def test_chunk_document_rejects_negative_overlap() -> None:
    with pytest.raises(ChunkingError, match="chunk_overlap must be non-negative"):
        chunk_document(ParsedDocument(text="x"), chunk_size=10, chunk_overlap=-1)


def test_chunk_document_clamps_overlap_at_or_over_size() -> None:
    doc = ParsedDocument(text="palavra " * 50, sections=[])
    for overlap in (10, 999):
        chunks = chunk_document(doc, chunk_size=10, chunk_overlap=overlap, strategy="fixed")
        assert chunks
        assert [c.position for c in chunks] == list(range(len(chunks)))
    # size == 1 clamps overlap 5 -> 0, one character per chunk.
    tiny = chunk_document(
        ParsedDocument(text="abc", sections=[]), chunk_size=1, chunk_overlap=5, strategy="fixed"
    )
    assert [c.text for c in tiny] == ["a", "b", "c"]


def test_chunk_document_clamp_runs_before_strategy_check() -> None:
    with pytest.raises(ChunkingError, match="Unknown chunking strategy"):
        chunk_document(ParsedDocument(text="x"), chunk_size=4, chunk_overlap=99, strategy="bogus")


def test_chunk_by_fixed_size_direct_clamp() -> None:
    doc = ParsedDocument(text="abcdefghij" * 5, sections=[])
    chunks = chunk_by_fixed_size(doc, chunk_size=10, chunk_overlap=999)
    assert chunks
    assert [c.position for c in chunks] == list(range(len(chunks)))
    # chunk_size == 1: overlap clamps to max(0, 0) == 0 via the max() guard.
    singles = chunk_by_fixed_size(ParsedDocument(text="abcdef"), chunk_size=1, chunk_overlap=5)
    assert [c.text for c in singles] == list("abcdef")


def test_split_text_direct_clamp_and_position_offset() -> None:
    chunks = _split_text(
        "hello world " * 10,
        chunk_size=10,
        chunk_overlap=999,
        section="S",
        page=3,
        start_position=5,
    )
    assert chunks
    assert [c.position for c in chunks] == list(range(5, 5 + len(chunks)))
    assert all(c.section == "S" and c.page == 3 for c in chunks)


def test_chunk_by_section_oversized_uses_split_clamp() -> None:
    doc = ParsedDocument(
        text="",
        sections=[Section(title="Big", content="word " * 100, text_source="ocr")],
    )
    chunks = chunk_by_section(doc, chunk_size=10, chunk_overlap=999)
    assert len(chunks) > 1
    assert all(c.text_source == "ocr" for c in chunks)


def test_split_text_empty_and_whitespace_only() -> None:
    assert _split_text("", chunk_size=10, chunk_overlap=2) == []
    # Whitespace-only windows are dropped but the stride still advances.
    assert _split_text(" " * 25, chunk_size=10, chunk_overlap=2) == []
    assert _split_text(" \n\t " * 10, chunk_size=8, chunk_overlap=0) == []


def test_split_text_leading_whitespace_advances_to_content() -> None:
    chunks = _split_text(" " * 12 + "hello world this is text", chunk_size=10, chunk_overlap=2)
    assert chunks
    assert all(c.text.strip() for c in chunks)
    assert chunks[0].text == "hello"
    assert [c.position for c in chunks] == list(range(len(chunks)))


@pytest.mark.parametrize(
    "make_chunks",
    [
        lambda: chunk_by_fixed_size(ParsedDocument(text="a" * 35), chunk_size=10, chunk_overlap=2),
        lambda: _split_text("a" * 35, chunk_size=10, chunk_overlap=2),
    ],
)
def test_unbroken_token_hard_cuts(make_chunks: Callable[[], Any]) -> None:
    chunks = make_chunks()
    # No space in the look-back window: hard cuts at the nominal end.
    assert [len(c.text) for c in chunks] == [10, 10, 10, 10, 3]
    assert [c.position for c in chunks] == list(range(len(chunks)))


def test_fixed_size_whitespace_only_text_yields_nothing() -> None:
    assert chunk_by_fixed_size(ParsedDocument(text="   \n  "), chunk_size=4, chunk_overlap=1) == []
    assert chunk_by_fixed_size(ParsedDocument(text=""), chunk_size=10) == []
    assert chunk_document(ParsedDocument(text=""), chunk_size=10, strategy="section") == []


def test_chunk_by_section_skips_whitespace_only_sections() -> None:
    doc = ParsedDocument(
        text="flat text that would fill fixed-size chunks",
        sections=[
            Section(title="", content="   "),
            Section(title="Real", content="content"),
            Section(title="  ", content=""),
        ],
    )
    chunks = chunk_by_section(doc, chunk_size=512)
    assert [(c.text, c.section, c.position) for c in chunks] == [("Real\ncontent", "Real", 0)]


def test_chunk_by_section_all_whitespace_sections_return_empty() -> None:
    doc = ParsedDocument(
        text="some flat text",
        sections=[Section(title="", content="  "), Section(title=" ", content="\n")],
    )
    # Sections exist (so no fixed-size fallback), but every one is
    # whitespace-only and therefore skipped.
    assert chunk_by_section(doc, chunk_size=512) == []


def test_chunk_by_section_title_only_section() -> None:
    doc = ParsedDocument(text="", sections=[Section(title="Title", content="")])
    chunks = chunk_by_section(doc, chunk_size=512)
    assert [(c.text, c.section) for c in chunks] == [("Title", "Title")]

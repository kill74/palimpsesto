"""OCR module tests with a fake engine (real OCR needs external binaries)."""

from __future__ import annotations

import pytest

from palimpsesto.ingest.ocr import (
    MAX_IMAGE_BYTES,
    OcrError,
    detect_scanned,
    ocr_pages,
)


class _FakeEngine:
    name = "fake"
    version = "0"

    def __init__(self, text: str = "texto reconhecido", confidence: float = 0.9) -> None:
        self.text = text
        self.confidence = confidence
        self.calls = 0

    def image_to_text(self, image: bytes) -> tuple[str, float]:
        self.calls += 1
        return self.text, self.confidence


def _render(_page: int) -> bytes:
    return b"fake-image-bytes"


def test_detect_scanned_rules() -> None:
    assert detect_scanned("", has_images=True) is True
    assert detect_scanned("pouco", has_images=True) is True
    assert detect_scanned("texto nativo longo e suficiente para não ser OCR", has_images=True) is False
    assert detect_scanned("", has_images=False) is False


def test_ocr_pages_returns_flagged_pages() -> None:
    engine = _FakeEngine(confidence=0.4)
    pages = ocr_pages(_render, engine, [1, 2], min_confidence=0.5)
    assert [p.page for p in pages] == [1, 2]
    assert all(p.text_source == "ocr" and p.low_confidence for p in pages)
    assert engine.calls == 2


def test_ocr_pages_bounds() -> None:
    with pytest.raises(OcrError, match="too many pages"):
        ocr_pages(_render, _FakeEngine(), list(range(100)), max_pages=5)


def test_ocr_pages_oversized_image() -> None:
    big = b"x" * (MAX_IMAGE_BYTES + 1)
    with pytest.raises(OcrError, match="too large"):
        ocr_pages(lambda _p: big, _FakeEngine(), [1])


def test_ocr_empty_text_is_explicit_failure() -> None:
    with pytest.raises(OcrError, match="empty text"):
        ocr_pages(_render, _FakeEngine(text="   "), [1])


def test_ocr_engine_error_is_wrapped() -> None:
    class _Boom(_FakeEngine):
        def image_to_text(self, image: bytes) -> tuple[str, float]:
            raise ValueError("engine exploded")

    with pytest.raises(OcrError, match="ocr_failed"):
        ocr_pages(_render, _Boom(), [1])


def test_tesseract_unavailable_without_extra() -> None:
    """Without pytesseract/binary, the engine raises a clear unavailable error."""
    from palimpsesto.ingest.ocr import OcrUnavailableError, TesseractEngine

    try:
        import pytesseract  # noqa: F401
    except ImportError:
        with pytest.raises(OcrUnavailableError):
            TesseractEngine()
    else:
        pytest.skip("pytesseract installed; real OCR path not asserted in CI")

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
    assert (
        detect_scanned("texto nativo longo e suficiente para não ser OCR", has_images=True) is False
    )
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


@pytest.mark.slow
def test_tesseract_accuracy_on_synthetic_renders() -> None:
    """SYNTHETIC renders only: measured tesseract exact-match rate (n=5).

    This is NOT a real-world OCR accuracy claim: the images are rendered at
    test time from a known string with a system font.
    """
    pytest.importorskip("pytesseract")
    from difflib import SequenceMatcher
    from io import BytesIO

    from PIL import Image, ImageDraw, ImageFont

    from palimpsesto.ingest.ocr import OcrUnavailableError, TesseractEngine

    try:
        engine = TesseractEngine(lang="por")
    except OcrUnavailableError:
        pytest.skip("tesseract binary not installed")
    import pytesseract

    if "por" not in pytesseract.get_languages(config=""):
        pytest.skip("tesseract 'por' language data not installed")
    from pathlib import Path

    fonts = sorted(Path("/usr/share/fonts").rglob("*.ttf"))
    if not fonts:
        pytest.skip("no system TTF font available")
    preferred = [f for f in fonts if "DejaVuSans.ttf" in str(f)] or fonts
    font = ImageFont.truetype(str(preferred[0]), 28)
    cases = [
        "O prazo e 30 dias.",
        "A taxa e 12,5 por cento.",
        "Data 2024-09-01.",
        "Total 1962.",
        "Valor 7.",
    ]

    def norm(value: str) -> str:
        return " ".join(value.lower().split())

    exact = 0
    similarities: list[float] = []
    confidences: list[float] = []
    for expected in cases:
        image = Image.new("RGB", (720, 90), "white")
        ImageDraw.Draw(image).text((15, 25), expected, fill="black", font=font)
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        got, confidence = engine.image_to_text(buffer.getvalue())
        assert 0.0 <= confidence <= 1.0
        confidences.append(confidence)
        exact += int(norm(got) == norm(expected))
        similarities.append(SequenceMatcher(None, norm(got), norm(expected)).ratio())
    mean_similarity = sum(similarities) / len(similarities)
    print(
        f"\nSYNTHETIC OCR (n={len(cases)}, engine=tesseract {engine.version}): "
        f"exact={exact}/{len(cases)} mean_char_similarity={mean_similarity:.3f} "
        f"mean_word_confidence={sum(confidences) / len(confidences):.3f}"
    )
    # Honest floor on clean rendered text (not a real-world accuracy claim).
    assert mean_similarity >= 0.8


class _ProvenanceImage:
    def save(self, buffer: object, format: str = "PNG") -> None:  # noqa: A002 - mirrors PIL save()
        del format
        buffer.write(b"\x89PNG fake")  # type: ignore[attr-defined]


class _ProvenancePage:
    def __init__(self, text: str, images: list[int]) -> None:
        self._text = text
        self.images = images

    def extract_text(self) -> str:
        return self._text

    def to_image(self, resolution: int = 300) -> object:
        del resolution
        return type("Rendered", (), {"original": _ProvenanceImage()})


class _ProvenanceEngine:
    name = "fake-ocr"
    version = "0"

    def image_to_text(self, image: bytes) -> tuple[str, float]:
        assert image.startswith(b"\x89PNG")
        return "texto reconhecido", 0.42


def test_page_text_native_when_text_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    from palimpsesto.config import settings
    from palimpsesto.ingest.parsing import page_text_with_provenance

    monkeypatch.setattr(settings, "ocr_enabled", True)
    page = _ProvenancePage("texto nativo", images=[1])
    assert page_text_with_provenance(page, _ProvenanceEngine()) == (
        "texto nativo",
        "native",
        None,
        None,
    )


def test_page_text_ocr_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from palimpsesto.config import settings
    from palimpsesto.ingest.parsing import page_text_with_provenance

    monkeypatch.setattr(settings, "ocr_enabled", False)
    page = _ProvenancePage("", images=[1])
    assert page_text_with_provenance(page, _ProvenanceEngine())[1] == "native"


def test_page_text_ocr_provenance(monkeypatch: pytest.MonkeyPatch) -> None:
    from palimpsesto.config import settings
    from palimpsesto.ingest.parsing import page_text_with_provenance

    monkeypatch.setattr(settings, "ocr_enabled", True)
    page = _ProvenancePage("", images=[1])
    text, source, confidence, engine = page_text_with_provenance(page, _ProvenanceEngine())
    assert (text, source, confidence, engine) == ("texto reconhecido", "ocr", 0.42, "fake-ocr")

"""Opt-in OCR for scanned pages (requires the `[ocr]` extra).

Native text extraction is always preferred. OCR is used only for pages with
images and little/no extractable text, is bounded (pages, bytes, confidence),
and any failure is explicit (`OcrError` / `ocr_failed`) -- never an empty text
treated as valid. Real accuracy cannot be claimed: the engine and rendering
binaries are external (tesseract/poppler), so tests use a fake engine.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

# A page with fewer native characters than this (but with images) looks scanned.
MIN_NATIVE_CHARS = 20
# Below this mean word confidence an OCR page is flagged low confidence.
MIN_CONFIDENCE = 0.5
# Hard bounds (decompression bombs / runaway cost).
MAX_PAGES = 50
MAX_IMAGE_BYTES = 20 * 1024 * 1024


class OcrError(RuntimeError):
    """OCR failed (engine error, bounds exceeded, or no engine)."""


class OcrUnavailableError(OcrError):
    """The OCR engine/extra is not installed."""


@dataclass(frozen=True)
class OcrPage:
    """OCR output for one page."""

    page: int
    text: str
    confidence: float
    text_source: str  # "ocr"
    low_confidence: bool


class OcrEngine(Protocol):
    """Minimal OCR engine interface (swappable, testable)."""

    name: str
    version: str

    def image_to_text(self, image: bytes) -> tuple[str, float]:
        """Return (text, mean confidence in [0,1]) for one page image."""
        ...


class TesseractEngine:
    """Tesseract via `pytesseract` (external binary; opt-in)."""

    name = "tesseract"

    def __init__(self, lang: str = "por") -> None:
        """Load pytesseract or raise a clear `OcrUnavailableError`."""
        try:
            import pytesseract
        except ImportError as exc:  # pragma: no cover - needs the extra
            raise OcrUnavailableError('OCR unavailable: pip install -e ".[ocr]"') from exc
        self._t = pytesseract
        self.lang = lang
        try:
            self.version = str(pytesseract.get_tesseract_version())
        except Exception as exc:  # noqa: BLE001 - binary missing
            raise OcrUnavailableError(f"tesseract binary unavailable: {exc}") from exc

    def image_to_text(self, image: bytes) -> tuple[str, float]:
        """OCR one image; returns joined text and mean word confidence."""
        from io import BytesIO

        from PIL import Image

        data = self._t.image_to_data(
            Image.open(BytesIO(image)), lang=self.lang, output_type=self._t.Output.DICT
        )
        words = [w for w in data.get("text", []) if str(w).strip()]
        confidences = []
        for raw in data.get("conf", []):
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if value >= 0:
                confidences.append(value / 100.0)
        mean = sum(confidences) / len(confidences) if confidences else 0.0
        return " ".join(words), mean


def detect_scanned(native_text: str, has_images: bool) -> bool:
    """True when a page has images but little/no extractable native text."""
    return has_images and len(native_text.strip()) < MIN_NATIVE_CHARS


def ocr_pages(
    render_page: Callable[[int], bytes],
    engine: OcrEngine,
    pages: list[int],
    *,
    min_confidence: float = MIN_CONFIDENCE,
    max_pages: int = MAX_PAGES,
) -> list[OcrPage]:
    """OCR the given page numbers with bounds and explicit failures.

    Args:
        render_page: Callable(page_number) -> image bytes (bounded by caller).
        engine: OCR engine implementation.
        pages: Page numbers to OCR.
        min_confidence: Threshold below which a page is flagged.
        max_pages: Hard cap on pages processed.

    Returns:
        One `OcrPage` per page, with `low_confidence` flagged.

    Raises:
        OcrError: On too many pages, oversized images, or engine failure.
    """
    if len(pages) > max_pages:
        raise OcrError(f"too many pages to OCR: {len(pages)} > {max_pages}")
    out: list[OcrPage] = []
    for page in pages:
        image = render_page(page)
        if not isinstance(image, (bytes, bytearray)) or not image:
            raise OcrError(f"ocr_failed: no image for page {page}")
        if len(image) > MAX_IMAGE_BYTES:
            raise OcrError(f"ocr_failed: page {page} image too large")
        try:
            text, confidence = engine.image_to_text(bytes(image))
        except OcrError:
            raise
        except Exception as exc:  # noqa: BLE001 - explicit failure, never empty text
            raise OcrError(f"ocr_failed on page {page}: {exc}") from exc
        if not text.strip():
            raise OcrError(f"ocr_failed: empty text on page {page}")
        out.append(
            OcrPage(
                page=page,
                text=text,
                confidence=confidence,
                text_source="ocr",
                low_confidence=confidence < min_confidence,
            )
        )
    return out

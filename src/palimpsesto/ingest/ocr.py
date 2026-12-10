"""Opt-in OCR for scanned pages (requires the ``[ocr]`` extra).

Native text extraction is always preferred. This module supplies the
bounded, explicitly-failing OCR machinery behind that preference:

* Bounds are hard caps, not tunables to raise casually: at most
  ``MAX_PAGES`` pages per call, ``MAX_IMAGE_BYTES`` per rendered page, and
  a 60-second tesseract subprocess timeout per page. They exist because OCR
  input is attacker-influenceable (a crafted PDF can declare huge media
  boxes) and because a hung engine subprocess would otherwise hold the
  caller's database session open indefinitely.
* Failures are explicit: engine errors, oversized images, and empty OCR
  output raise ``OcrError`` (callers surface this as ``ocr_failed``) rather
  than silently yielding empty text that downstream code would index as a
  valid, content-less page. Confidence is *flagged*
  (``low_confidence``), not used to discard text -- a low-confidence page
  is still evidence, just marked as such.
* The engine is a small protocol (``OcrEngine``) because the real engine
  needs external binaries (tesseract/poppler) whose accuracy cannot be
  claimed or reproduced in tests; tests inject a fake engine instead.

The PDF parsing path (``parsing.page_text_with_provenance``) uses the same
engine idea but gates OCR on a page having *no* stripped native text at
all, whereas :func:`detect_scanned` here implements the looser
``< MIN_NATIVE_CHARS`` heuristic. Keep that distinction in mind: the helper
is not what the parser currently calls.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

# Fewer stripped native chars than this (with images present) looks scanned.
# Used only by detect_scanned(); the PDF parser's own gate is stricter.
MIN_NATIVE_CHARS = 20
# Mean word confidence (0..1) below which a page is flagged low confidence.
MIN_CONFIDENCE = 0.5
# Hard bounds against decompression bombs and runaway OCR cost: a document
# claiming hundreds of pages or a gigantic image area is rejected, not rendered.
MAX_PAGES = 50
MAX_IMAGE_BYTES = 20 * 1024 * 1024
# Per-page tesseract subprocess timeout (seconds): a pathological page must
# fail explicitly instead of hanging the caller (and its DB session) forever.
OCR_TIMEOUT_SECONDS = 60


class OcrError(RuntimeError):
    """OCR failed explicitly (engine error, bound exceeded, empty output)."""


class OcrUnavailableError(OcrError):
    """The OCR extra or the tesseract binary is not installed."""


@dataclass(frozen=True)
class OcrPage:
    """OCR output for one page: text plus provenance and a confidence flag.

    ``confidence`` is mean word confidence in [0, 1]; ``low_confidence`` is
    precomputed against the caller's threshold so downstream code stores a
    flag instead of re-deriving policy. ``text_source`` is always ``"ocr"``
    for pages produced by :func:`ocr_pages`.
    """

    page: int
    text: str
    confidence: float
    text_source: str  # "ocr"
    low_confidence: bool


class OcrEngine(Protocol):
    """Minimal OCR engine interface (swappable, testable).

    Implementations must expose a stable ``name`` (recorded as provenance
    on every OCR chunk) and a ``version`` string, and must signal failure
    by raising rather than returning empty text -- :func:`ocr_pages`
    depends on that contract to keep failures explicit.
    """

    name: str
    version: str

    def image_to_text(self, image: bytes) -> tuple[str, float]:
        """OCR one encoded page image.

        Args:
            image: Encoded image bytes (format is engine-defined; the
                tesseract implementation decodes via Pillow).

        Returns:
            Tuple of ``(text, mean_confidence)`` with confidence in [0, 1].
            Implementations may block (subprocess/engine call); callers on
            an event loop must offload them.
        """
        ...


class TesseractEngine:
    """Tesseract via ``pytesseract`` (external binary; opt-in ``[ocr]`` extra).

    Construction is deliberately fail-fast: it imports ``pytesseract`` and
    probes the binary version (a subprocess) up front, so a missing extra
    or binary surfaces as ``OcrUnavailableError`` at engine creation --
    which the parsing layer caches per language -- rather than mid-document.
    """

    name = "tesseract"

    def __init__(self, lang: str = "por") -> None:
        """Load pytesseract and probe the tesseract binary version.

        Args:
            lang: Tesseract language code (default Portuguese ``"por"``).

        Raises:
            OcrUnavailableError: If the ``[ocr]`` extra is not installed,
                or the tesseract binary cannot be found/executed.
        """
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
        """OCR one image via a time-bounded tesseract subprocess.

        Args:
            image: Encoded image bytes, decoded here with Pillow.

        Returns:
            ``(text, mean_confidence)`` where text is the recognised words
            joined by single spaces and confidence is the mean of tesseract
            per-word confidences scaled to [0, 1] (negative sentinel values
            for non-words are ignored; ``0.0`` when no usable confidence
            exists). Empty text is returned as-is -- rejecting it is the
            caller's policy (``ocr_pages`` does; the raw PDF path does not).

        Notes:
            Blocking: runs a subprocess with a 60-second timeout
            (``OCR_TIMEOUT_SECONDS``). ``pytesseract``/Pillow errors (bad
            image bytes, timeout) propagate unwrapped from here; wrapping
            into ``OcrError`` is ``ocr_pages``' job.
        """
        from io import BytesIO

        from PIL import Image

        # Bounded subprocess: a pathological page must not hang tesseract
        # (and with it the caller's DB session) forever.
        with Image.open(BytesIO(image)) as pil_image:
            data = self._t.image_to_data(
                pil_image,
                lang=self.lang,
                output_type=self._t.Output.DICT,
                timeout=OCR_TIMEOUT_SECONDS,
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
    """Report whether a page looks scanned under the ``MIN_NATIVE_CHARS`` heuristic.

    Args:
        native_text: Text already extracted natively from the page.
        has_images: Whether the page contains images (a scanned page's
            content lives in an image, so no images means not scanned).

    Returns:
        ``True`` when images are present but stripped native text is
        shorter than ``MIN_NATIVE_CHARS`` (20). Note: the PDF parser does
        not currently call this helper -- its gate is any non-empty
        stripped native text -- so treat this as the standalone heuristic
        its tests pin, not as a description of parser behaviour.
    """
    return has_images and len(native_text.strip()) < MIN_NATIVE_CHARS


def ocr_pages(
    render_page: Callable[[int], bytes],
    engine: OcrEngine,
    pages: list[int],
    *,
    min_confidence: float = MIN_CONFIDENCE,
    max_pages: int = MAX_PAGES,
) -> list[OcrPage]:
    """OCR the given pages under hard bounds, failing explicitly and atomically.

    Ordering matters: the page-count bound is checked before any rendering
    work starts, then each page is rendered, size-checked, and OCRed in
    sequence. Any failure aborts the whole call -- no partial result list
    is returned, so callers never index half a document's OCR output.

    Args:
        render_page: Callable(page_number) -> image bytes. Its own
            exceptions propagate unwrapped; the returned bytes are checked
            here for type/emptiness and the ``MAX_IMAGE_BYTES`` cap.
        engine: OCR engine implementation (see ``OcrEngine``). Blocking
            engines block here; offload if calling from an event loop.
        pages: Page numbers to OCR, processed in the given order.
        min_confidence: Threshold below which a page gets
            ``low_confidence=True`` (flagged, never rejected).
        max_pages: Hard cap on pages processed in one call.

    Returns:
        One ``OcrPage`` per requested page, in request order.

    Raises:
        OcrError: If ``pages`` exceeds ``max_pages``; if a rendered image
            is missing/empty or exceeds ``MAX_IMAGE_BYTES``; if the engine
            raises a non-``OcrError`` (wrapped as ``ocr_failed``), while an
            engine-raised ``OcrError`` propagates unchanged; or if the
            engine returns whitespace-only text for a page.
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

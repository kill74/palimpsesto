"""Classification of section changes between document versions.

ChangeType (output strings are PT-PT per PALIMPSESTO.md §F4):
  inalterada | adicionada | removida | alterada_no_significado |
  reformulada_mesmo_significado

Rules (in precedence order):
1. old is None -> adicionada; new is None -> removida.
2. normalized sha256 identical -> inalterada.
3. DETERMINISTIC regex: if numbers, dates, or negations differ between
   old and new -> always alterada_no_significado (never rely on NLI).
4. NLI BIDIRECTIONAL: nli_ab = NLI(old -> new), nli_ba = NLI(new -> old).
   entailment in BOTH directions -> reformulada_mesmo_significado;
   otherwise -> alterada_no_significado (conservative default).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from enum import Enum

from palimpsesto.llm.nli import NLIClassifier
from mutmut.mutation.trampoline import wrap_in_trampoline as _mutmut_mutated, MutantDict


from mutmut.mutation.trampoline import get_class_attribute as _mutmut_get_class_attribute

# --- Change types -------------------------------------------------------


class ChangeType(str, Enum):
    """Canonical change types; `.value` is the PT-PT output string."""

    INALTERADA = "inalterada"
    ADICIONADA = "adicionada"
    REMOVIDA = "removida"
    ALTERADA_NO_SIGNIFICADO = "alterada_no_significado"
    REFORMULADA_MESMO_SIGNIFICADO = "reformulada_mesmo_significado"


@dataclass
class ChangeClassification:
    """Result of classifying one section change."""

    change_type: ChangeType
    nli_ab: str | None = None  # old -> new label
    nli_ba: str | None = None  # new -> old label
    nli_ab_score: float | None = None
    nli_ba_score: float | None = None
    nli_available: bool = True
    nli_status: str = "ok"
    # Independent of similarity/NLI (see `change_kind`).
    change_kind: str = "modified"

    @property
    def output(self) -> str:
        """Human-readable classification output string."""
        return self.change_type.value


# --- Regexes ------------------------------------------------------------

# Numbers: integers + decimals (PT comma or EN dot) + optional %.
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?[ºª°]?%?")

_NUMBER_WORDS = {
    "zero": "0",
    "um": "1",
    "uma": "1",
    "dois": "2",
    "duas": "2",
    "três": "3",
    "tres": "3",
    "quatro": "4",
    "cinco": "5",
    "seis": "6",
    "sete": "7",
    "oito": "8",
    "nove": "9",
    "dez": "10",
    "primeiro": "1",
    "primeira": "1",
    "primeiros": "1",
    "primeiras": "1",
    "segundo": "2",
    "segunda": "2",
    "terceiro": "3",
    "terceira": "3",
    "quarto": "4",
    "quarta": "4",
    "quinto": "5",
    "quinta": "5",
    "décimo": "10",
    "décima": "10",
}
_NUMBER_WORD_RE = re.compile(
    r"\b(" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True)) + r")\b", re.IGNORECASE
)

_DISTINGUISHING_PAIRS = [
    ({"úteis", "uteis"}, {"corridos"}),
    ({"útil", "util"}, {"corrido"}),
]

# Dates: ISO 2024-09-01, DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY.
_DATE_ISO_RE = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b")
_DATE_DMY_RE = re.compile(r"\b\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}\b")

# Negation markers (PT-PT + EN).
_NEGATION_RE = re.compile(
    r"\b(não|nao|nunca|jamais|sem|nenhum|nenhuma|nenhuns|nenhumas|not|no|never|without|none)\b",
    re.IGNORECASE,
)

_WS_RE = re.compile(r"\s+")
_MD_FMT_RE = re.compile(r"[*_`#]+")
mutants_x_normalize_text__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x_normalize_text__mutmut)
def normalize_text(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", _MD_FMT_RE.sub("", text).strip()).lower()


def x_normalize_text__mutmut_orig(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", _MD_FMT_RE.sub("", text).strip()).lower()


def x_normalize_text__mutmut_1(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", _MD_FMT_RE.sub("", text).strip()).upper()


def x_normalize_text__mutmut_2(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(None, _MD_FMT_RE.sub("", text).strip()).lower()


def x_normalize_text__mutmut_3(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", None).lower()


def x_normalize_text__mutmut_4(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(_MD_FMT_RE.sub("", text).strip()).lower()


def x_normalize_text__mutmut_5(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", ).lower()


def x_normalize_text__mutmut_6(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub("XX XX", _MD_FMT_RE.sub("", text).strip()).lower()


def x_normalize_text__mutmut_7(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", _MD_FMT_RE.sub(None, text).strip()).lower()


def x_normalize_text__mutmut_8(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", _MD_FMT_RE.sub("", None).strip()).lower()


def x_normalize_text__mutmut_9(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", _MD_FMT_RE.sub(text).strip()).lower()


def x_normalize_text__mutmut_10(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", _MD_FMT_RE.sub("", ).strip()).lower()


def x_normalize_text__mutmut_11(text: str) -> str:
    """Normalize for hashing/comparison: trim, collapse whitespace, lower.

    Args:
        text: Input string.

    Returns:
        Normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    return _WS_RE.sub(" ", _MD_FMT_RE.sub("XXXX", text).strip()).lower()

mutants_x_normalize_text__mutmut['_mutmut_orig'] = x_normalize_text__mutmut_orig # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_1'] = x_normalize_text__mutmut_1 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_2'] = x_normalize_text__mutmut_2 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_3'] = x_normalize_text__mutmut_3 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_4'] = x_normalize_text__mutmut_4 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_5'] = x_normalize_text__mutmut_5 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_6'] = x_normalize_text__mutmut_6 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_7'] = x_normalize_text__mutmut_7 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_8'] = x_normalize_text__mutmut_8 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_9'] = x_normalize_text__mutmut_9 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_10'] = x_normalize_text__mutmut_10 # type: ignore # mutmut generated
mutants_x_normalize_text__mutmut['x_normalize_text__mutmut_11'] = x_normalize_text__mutmut_11 # type: ignore # mutmut generated
mutants_x_normalized_hash__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x_normalized_hash__mutmut)
def normalized_hash(text: str) -> str:
    """SHA-256 of normalized text (used to detect `inalterada`)."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def x_normalized_hash__mutmut_orig(text: str) -> str:
    """SHA-256 of normalized text (used to detect `inalterada`)."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def x_normalized_hash__mutmut_1(text: str) -> str:
    """SHA-256 of normalized text (used to detect `inalterada`)."""
    return hashlib.sha256(None).hexdigest()


def x_normalized_hash__mutmut_2(text: str) -> str:
    """SHA-256 of normalized text (used to detect `inalterada`)."""
    return hashlib.sha256(normalize_text(text).encode(None)).hexdigest()


def x_normalized_hash__mutmut_3(text: str) -> str:
    """SHA-256 of normalized text (used to detect `inalterada`)."""
    return hashlib.sha256(normalize_text(None).encode("utf-8")).hexdigest()


def x_normalized_hash__mutmut_4(text: str) -> str:
    """SHA-256 of normalized text (used to detect `inalterada`)."""
    return hashlib.sha256(normalize_text(text).encode("XXutf-8XX")).hexdigest()


def x_normalized_hash__mutmut_5(text: str) -> str:
    """SHA-256 of normalized text (used to detect `inalterada`)."""
    return hashlib.sha256(normalize_text(text).encode("UTF-8")).hexdigest()

mutants_x_normalized_hash__mutmut['_mutmut_orig'] = x_normalized_hash__mutmut_orig # type: ignore # mutmut generated
mutants_x_normalized_hash__mutmut['x_normalized_hash__mutmut_1'] = x_normalized_hash__mutmut_1 # type: ignore # mutmut generated
mutants_x_normalized_hash__mutmut['x_normalized_hash__mutmut_2'] = x_normalized_hash__mutmut_2 # type: ignore # mutmut generated
mutants_x_normalized_hash__mutmut['x_normalized_hash__mutmut_3'] = x_normalized_hash__mutmut_3 # type: ignore # mutmut generated
mutants_x_normalized_hash__mutmut['x_normalized_hash__mutmut_4'] = x_normalized_hash__mutmut_4 # type: ignore # mutmut generated
mutants_x_normalized_hash__mutmut['x_normalized_hash__mutmut_5'] = x_normalized_hash__mutmut_5 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x_extract_numbers_and_dates__mutmut)
def extract_numbers_and_dates(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_orig(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_1(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = None

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_2(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = None
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_3(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) - _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_4(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(None) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_5(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(None)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_6(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(None)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_7(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = None
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_8(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(None, text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_9(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", None)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_10(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_11(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", )
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_12(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub("XX XX", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_13(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = None

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_14(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(None, scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_15(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", None)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_16(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_17(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", )

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_18(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub("XX XX", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_19(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(None):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_20(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(None)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_21(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(None):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_22(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(None)

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_23(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).upper()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_24(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(None).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_25(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(1).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_26(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = None
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_27(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = None
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_28(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = None
        if key not in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_29(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key in seen:
            seen.add(key)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_30(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(None)
            out.append(tok)
    return out


def x_extract_numbers_and_dates__mutmut_31(text: str) -> list[str]:
    """Extract numeric + date tokens (for change detection & grounding check).

    Returns canonical strings; order preserved, duplicates removed.
    Numbers with PT comma are normalized to keep original form for
    literal checks; we return the literal token as found.
    """
    tokens: list[str] = []

    # Dates first (so date digits aren't double counted as plain numbers).
    dates = _DATE_ISO_RE.findall(text) + _DATE_DMY_RE.findall(text)
    for d in dates:
        tokens.append(d)

    # Remove dates before scanning bare numbers.
    scrubbed = _DATE_ISO_RE.sub(" ", text)
    scrubbed = _DATE_DMY_RE.sub(" ", scrubbed)

    for num in _NUMBER_RE.findall(scrubbed):
        tokens.append(num)

    for m in _NUMBER_WORD_RE.finditer(scrubbed):
        tokens.append(_NUMBER_WORDS[m.group(0).lower()])

    # De-duplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        key = tok
        if key not in seen:
            seen.add(key)
            out.append(None)
    return out

mutants_x_extract_numbers_and_dates__mutmut['_mutmut_orig'] = x_extract_numbers_and_dates__mutmut_orig # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_1'] = x_extract_numbers_and_dates__mutmut_1 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_2'] = x_extract_numbers_and_dates__mutmut_2 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_3'] = x_extract_numbers_and_dates__mutmut_3 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_4'] = x_extract_numbers_and_dates__mutmut_4 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_5'] = x_extract_numbers_and_dates__mutmut_5 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_6'] = x_extract_numbers_and_dates__mutmut_6 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_7'] = x_extract_numbers_and_dates__mutmut_7 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_8'] = x_extract_numbers_and_dates__mutmut_8 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_9'] = x_extract_numbers_and_dates__mutmut_9 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_10'] = x_extract_numbers_and_dates__mutmut_10 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_11'] = x_extract_numbers_and_dates__mutmut_11 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_12'] = x_extract_numbers_and_dates__mutmut_12 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_13'] = x_extract_numbers_and_dates__mutmut_13 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_14'] = x_extract_numbers_and_dates__mutmut_14 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_15'] = x_extract_numbers_and_dates__mutmut_15 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_16'] = x_extract_numbers_and_dates__mutmut_16 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_17'] = x_extract_numbers_and_dates__mutmut_17 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_18'] = x_extract_numbers_and_dates__mutmut_18 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_19'] = x_extract_numbers_and_dates__mutmut_19 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_20'] = x_extract_numbers_and_dates__mutmut_20 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_21'] = x_extract_numbers_and_dates__mutmut_21 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_22'] = x_extract_numbers_and_dates__mutmut_22 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_23'] = x_extract_numbers_and_dates__mutmut_23 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_24'] = x_extract_numbers_and_dates__mutmut_24 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_25'] = x_extract_numbers_and_dates__mutmut_25 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_26'] = x_extract_numbers_and_dates__mutmut_26 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_27'] = x_extract_numbers_and_dates__mutmut_27 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_28'] = x_extract_numbers_and_dates__mutmut_28 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_29'] = x_extract_numbers_and_dates__mutmut_29 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_30'] = x_extract_numbers_and_dates__mutmut_30 # type: ignore # mutmut generated
mutants_x_extract_numbers_and_dates__mutmut['x_extract_numbers_and_dates__mutmut_31'] = x_extract_numbers_and_dates__mutmut_31 # type: ignore # mutmut generated
mutants_x_extract_negations__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x_extract_negations__mutmut)
def extract_negations(text: str) -> list[str]:
    """Extract negation markers (lowercased)."""
    return [m.group(0).lower() for m in _NEGATION_RE.finditer(text)]


def x_extract_negations__mutmut_orig(text: str) -> list[str]:
    """Extract negation markers (lowercased)."""
    return [m.group(0).lower() for m in _NEGATION_RE.finditer(text)]


def x_extract_negations__mutmut_1(text: str) -> list[str]:
    """Extract negation markers (lowercased)."""
    return [m.group(0).upper() for m in _NEGATION_RE.finditer(text)]


def x_extract_negations__mutmut_2(text: str) -> list[str]:
    """Extract negation markers (lowercased)."""
    return [m.group(None).lower() for m in _NEGATION_RE.finditer(text)]


def x_extract_negations__mutmut_3(text: str) -> list[str]:
    """Extract negation markers (lowercased)."""
    return [m.group(1).lower() for m in _NEGATION_RE.finditer(text)]


def x_extract_negations__mutmut_4(text: str) -> list[str]:
    """Extract negation markers (lowercased)."""
    return [m.group(0).lower() for m in _NEGATION_RE.finditer(None)]

mutants_x_extract_negations__mutmut['_mutmut_orig'] = x_extract_negations__mutmut_orig # type: ignore # mutmut generated
mutants_x_extract_negations__mutmut['x_extract_negations__mutmut_1'] = x_extract_negations__mutmut_1 # type: ignore # mutmut generated
mutants_x_extract_negations__mutmut['x_extract_negations__mutmut_2'] = x_extract_negations__mutmut_2 # type: ignore # mutmut generated
mutants_x_extract_negations__mutmut['x_extract_negations__mutmut_3'] = x_extract_negations__mutmut_3 # type: ignore # mutmut generated
mutants_x_extract_negations__mutmut['x_extract_negations__mutmut_4'] = x_extract_negations__mutmut_4 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x__canonical_number__mutmut)
def _canonical_number(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(",", ".").rstrip("ºª°%")


def x__canonical_number__mutmut_orig(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(",", ".").rstrip("ºª°%")


def x__canonical_number__mutmut_1(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(",", ".").rstrip(None)


def x__canonical_number__mutmut_2(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(",", ".").lstrip("ºª°%")


def x__canonical_number__mutmut_3(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(None, ".").rstrip("ºª°%")


def x__canonical_number__mutmut_4(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(",", None).rstrip("ºª°%")


def x__canonical_number__mutmut_5(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(".").rstrip("ºª°%")


def x__canonical_number__mutmut_6(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(",", ).rstrip("ºª°%")


def x__canonical_number__mutmut_7(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().upper().replace(",", ".").rstrip("ºª°%")


def x__canonical_number__mutmut_8(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace("XX,XX", ".").rstrip("ºª°%")


def x__canonical_number__mutmut_9(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(",", "XX.XX").rstrip("ºª°%")


def x__canonical_number__mutmut_10(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(",", ".").rstrip("XXºª°%XX")

mutants_x__canonical_number__mutmut['_mutmut_orig'] = x__canonical_number__mutmut_orig # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_1'] = x__canonical_number__mutmut_1 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_2'] = x__canonical_number__mutmut_2 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_3'] = x__canonical_number__mutmut_3 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_4'] = x__canonical_number__mutmut_4 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_5'] = x__canonical_number__mutmut_5 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_6'] = x__canonical_number__mutmut_6 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_7'] = x__canonical_number__mutmut_7 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_8'] = x__canonical_number__mutmut_8 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_9'] = x__canonical_number__mutmut_9 # type: ignore # mutmut generated
mutants_x__canonical_number__mutmut['x__canonical_number__mutmut_10'] = x__canonical_number__mutmut_10 # type: ignore # mutmut generated
mutants_x__numeric_key__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x__numeric_key__mutmut)
def _numeric_key(tokens: list[str]) -> list[str]:
    """Sorted canonical numeric tokens for equality comparison."""
    return sorted(_canonical_number(t) for t in tokens)


def x__numeric_key__mutmut_orig(tokens: list[str]) -> list[str]:
    """Sorted canonical numeric tokens for equality comparison."""
    return sorted(_canonical_number(t) for t in tokens)


def x__numeric_key__mutmut_1(tokens: list[str]) -> list[str]:
    """Sorted canonical numeric tokens for equality comparison."""
    return sorted(None)


def x__numeric_key__mutmut_2(tokens: list[str]) -> list[str]:
    """Sorted canonical numeric tokens for equality comparison."""
    return sorted(_canonical_number(None) for t in tokens)

mutants_x__numeric_key__mutmut['_mutmut_orig'] = x__numeric_key__mutmut_orig # type: ignore # mutmut generated
mutants_x__numeric_key__mutmut['x__numeric_key__mutmut_1'] = x__numeric_key__mutmut_1 # type: ignore # mutmut generated
mutants_x__numeric_key__mutmut['x__numeric_key__mutmut_2'] = x__numeric_key__mutmut_2 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x_signatures_differ__mutmut)
def signatures_differ(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_orig(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_1(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = None
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_2(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(None)
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_3(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(None))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_4(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = None
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_5(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(None)
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_6(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(None))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_7(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums == new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_8(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return False

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_9(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = None
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_10(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(None)
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_11(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(None))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_12(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = None
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_13(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(None)
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_14(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(None))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_15(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) == len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_16(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return False
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_17(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg == new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_18(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return False
    return _distinguishing_keywords_differ(old, new)


def x_signatures_differ__mutmut_19(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(None, new)


def x_signatures_differ__mutmut_20(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, None)


def x_signatures_differ__mutmut_21(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(new)


def x_signatures_differ__mutmut_22(old: str, new: str) -> bool:
    """True if numbers, dates, or negations differ between old and new."""
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(extract_negations(old))
    new_neg = sorted(extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, )

mutants_x_signatures_differ__mutmut['_mutmut_orig'] = x_signatures_differ__mutmut_orig # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_1'] = x_signatures_differ__mutmut_1 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_2'] = x_signatures_differ__mutmut_2 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_3'] = x_signatures_differ__mutmut_3 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_4'] = x_signatures_differ__mutmut_4 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_5'] = x_signatures_differ__mutmut_5 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_6'] = x_signatures_differ__mutmut_6 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_7'] = x_signatures_differ__mutmut_7 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_8'] = x_signatures_differ__mutmut_8 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_9'] = x_signatures_differ__mutmut_9 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_10'] = x_signatures_differ__mutmut_10 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_11'] = x_signatures_differ__mutmut_11 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_12'] = x_signatures_differ__mutmut_12 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_13'] = x_signatures_differ__mutmut_13 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_14'] = x_signatures_differ__mutmut_14 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_15'] = x_signatures_differ__mutmut_15 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_16'] = x_signatures_differ__mutmut_16 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_17'] = x_signatures_differ__mutmut_17 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_18'] = x_signatures_differ__mutmut_18 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_19'] = x_signatures_differ__mutmut_19 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_20'] = x_signatures_differ__mutmut_20 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_21'] = x_signatures_differ__mutmut_21 # type: ignore # mutmut generated
mutants_x_signatures_differ__mutmut['x_signatures_differ__mutmut_22'] = x_signatures_differ__mutmut_22 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x__distinguishing_keywords_differ__mutmut)
def _distinguishing_keywords_differ(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_orig(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_1(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = None
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_2(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.upper()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_3(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = None
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_4(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.upper()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_5(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) and (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_6(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) or any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_7(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(None) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_8(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k not in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_9(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(None)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_10(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k not in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_11(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) or any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_12(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(None) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_13(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k not in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_14(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(None)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_15(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k not in new_l for k in group_x)
        ):
            return True
    return False


def x__distinguishing_keywords_differ__mutmut_16(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return False
    return False


def x__distinguishing_keywords_differ__mutmut_17(old: str, new: str) -> bool:
    """Semantic distinction when numbers match (e.g. úteis vs corridos)."""
    old_l = old.lower()
    new_l = new.lower()
    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (any(k in old_l for k in group_x) and any(k in new_l for k in group_y)) or (
            any(k in old_l for k in group_y) and any(k in new_l for k in group_x)
        ):
            return True
    return True

mutants_x__distinguishing_keywords_differ__mutmut['_mutmut_orig'] = x__distinguishing_keywords_differ__mutmut_orig # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_1'] = x__distinguishing_keywords_differ__mutmut_1 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_2'] = x__distinguishing_keywords_differ__mutmut_2 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_3'] = x__distinguishing_keywords_differ__mutmut_3 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_4'] = x__distinguishing_keywords_differ__mutmut_4 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_5'] = x__distinguishing_keywords_differ__mutmut_5 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_6'] = x__distinguishing_keywords_differ__mutmut_6 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_7'] = x__distinguishing_keywords_differ__mutmut_7 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_8'] = x__distinguishing_keywords_differ__mutmut_8 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_9'] = x__distinguishing_keywords_differ__mutmut_9 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_10'] = x__distinguishing_keywords_differ__mutmut_10 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_11'] = x__distinguishing_keywords_differ__mutmut_11 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_12'] = x__distinguishing_keywords_differ__mutmut_12 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_13'] = x__distinguishing_keywords_differ__mutmut_13 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_14'] = x__distinguishing_keywords_differ__mutmut_14 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_15'] = x__distinguishing_keywords_differ__mutmut_15 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_16'] = x__distinguishing_keywords_differ__mutmut_16 # type: ignore # mutmut generated
mutants_x__distinguishing_keywords_differ__mutmut['x__distinguishing_keywords_differ__mutmut_17'] = x__distinguishing_keywords_differ__mutmut_17 # type: ignore # mutmut generated


# Modality vocabulary (PT-PT): a flip is a semantic risk even at high similarity.
_MODALITY_RE = re.compile(
    r"\b(não pode|não deve|pode|podem|deve|devem|é proibido|é permitido|é obrigatório|"
    r"é opcional|proibido|permitido|obrigatório|opcional)\b",
    re.IGNORECASE,
)
# Capitalized tokens that are not entities (sentence starters / function words).
_ENTITY_STOP = {
    "o", "a", "os", "as", "um", "uma", "de", "da", "do", "das", "dos", "em", "no",
    "na", "nos", "nas", "este", "esta", "esse", "essa", "qual", "quais", "segundo",
    "se", "não", "e", "ou", "para", "por", "com", "que", "artigo", "secção", "versão",
}
mutants_x_extract_modalities__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x_extract_modalities__mutmut)
def extract_modalities(text: str) -> list[str]:
    """Modality markers (lowercased) present in `text`."""
    return sorted({m.group(0).lower() for m in _MODALITY_RE.finditer(text)})


def x_extract_modalities__mutmut_orig(text: str) -> list[str]:
    """Modality markers (lowercased) present in `text`."""
    return sorted({m.group(0).lower() for m in _MODALITY_RE.finditer(text)})


def x_extract_modalities__mutmut_1(text: str) -> list[str]:
    """Modality markers (lowercased) present in `text`."""
    return sorted(None)


def x_extract_modalities__mutmut_2(text: str) -> list[str]:
    """Modality markers (lowercased) present in `text`."""
    return sorted({m.group(0).upper() for m in _MODALITY_RE.finditer(text)})


def x_extract_modalities__mutmut_3(text: str) -> list[str]:
    """Modality markers (lowercased) present in `text`."""
    return sorted({m.group(None).lower() for m in _MODALITY_RE.finditer(text)})


def x_extract_modalities__mutmut_4(text: str) -> list[str]:
    """Modality markers (lowercased) present in `text`."""
    return sorted({m.group(1).lower() for m in _MODALITY_RE.finditer(text)})


def x_extract_modalities__mutmut_5(text: str) -> list[str]:
    """Modality markers (lowercased) present in `text`."""
    return sorted({m.group(0).lower() for m in _MODALITY_RE.finditer(None)})

mutants_x_extract_modalities__mutmut['_mutmut_orig'] = x_extract_modalities__mutmut_orig # type: ignore # mutmut generated
mutants_x_extract_modalities__mutmut['x_extract_modalities__mutmut_1'] = x_extract_modalities__mutmut_1 # type: ignore # mutmut generated
mutants_x_extract_modalities__mutmut['x_extract_modalities__mutmut_2'] = x_extract_modalities__mutmut_2 # type: ignore # mutmut generated
mutants_x_extract_modalities__mutmut['x_extract_modalities__mutmut_3'] = x_extract_modalities__mutmut_3 # type: ignore # mutmut generated
mutants_x_extract_modalities__mutmut['x_extract_modalities__mutmut_4'] = x_extract_modalities__mutmut_4 # type: ignore # mutmut generated
mutants_x_extract_modalities__mutmut['x_extract_modalities__mutmut_5'] = x_extract_modalities__mutmut_5 # type: ignore # mutmut generated


_ENTITY_WORD = re.compile(r"[A-ZÀ-Ý][\wÀ-ÿ]+")
mutants_x__entity_tokens__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x__entity_tokens__mutmut)
def _entity_tokens(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_orig(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_1(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = None
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_2(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(None):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_3(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = None
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_4(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() + 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_5(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 2
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_6(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 or text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_7(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j > 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_8(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 1 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_9(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j = 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_10(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j += 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_11(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 2
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_12(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 and text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_13(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j <= 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_14(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 1 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_15(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] not in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_16(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in "XX.!?XX":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_17(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            break  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_18(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = None
        if word.lower() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_19(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.upper() not in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_20(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() in _ENTITY_STOP:
            tokens.add(word)
    return tokens


def x__entity_tokens__mutmut_21(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Single regex pass; a token right after start/`.!?` is sentence-initial and
    skipped (same rule as before, without building every sentence string).
    """
    tokens: set[str] = set()
    for match in _ENTITY_WORD.finditer(text):
        j = match.start() - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        if j < 0 or text[j] in ".!?":
            continue  # sentence-initial capital
        word = match.group()
        if word.lower() not in _ENTITY_STOP:
            tokens.add(None)
    return tokens

mutants_x__entity_tokens__mutmut['_mutmut_orig'] = x__entity_tokens__mutmut_orig # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_1'] = x__entity_tokens__mutmut_1 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_2'] = x__entity_tokens__mutmut_2 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_3'] = x__entity_tokens__mutmut_3 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_4'] = x__entity_tokens__mutmut_4 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_5'] = x__entity_tokens__mutmut_5 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_6'] = x__entity_tokens__mutmut_6 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_7'] = x__entity_tokens__mutmut_7 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_8'] = x__entity_tokens__mutmut_8 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_9'] = x__entity_tokens__mutmut_9 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_10'] = x__entity_tokens__mutmut_10 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_11'] = x__entity_tokens__mutmut_11 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_12'] = x__entity_tokens__mutmut_12 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_13'] = x__entity_tokens__mutmut_13 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_14'] = x__entity_tokens__mutmut_14 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_15'] = x__entity_tokens__mutmut_15 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_16'] = x__entity_tokens__mutmut_16 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_17'] = x__entity_tokens__mutmut_17 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_18'] = x__entity_tokens__mutmut_18 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_19'] = x__entity_tokens__mutmut_19 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_20'] = x__entity_tokens__mutmut_20 # type: ignore # mutmut generated
mutants_x__entity_tokens__mutmut['x__entity_tokens__mutmut_21'] = x__entity_tokens__mutmut_21 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x__semantic_risk__mutmut)
def _semantic_risk(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_orig(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_1(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(None, new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_2(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, None):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_3(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_4(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, ):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_5(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return False
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_6(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(None) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_7(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) == extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_8(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) != extract_modalities(None):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_9(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return False
    return _entity_tokens(old) != _entity_tokens(new)


def x__semantic_risk__mutmut_10(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(None) != _entity_tokens(new)


def x__semantic_risk__mutmut_11(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) == _entity_tokens(new)


def x__semantic_risk__mutmut_12(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(None)

mutants_x__semantic_risk__mutmut['_mutmut_orig'] = x__semantic_risk__mutmut_orig # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_1'] = x__semantic_risk__mutmut_1 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_2'] = x__semantic_risk__mutmut_2 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_3'] = x__semantic_risk__mutmut_3 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_4'] = x__semantic_risk__mutmut_4 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_5'] = x__semantic_risk__mutmut_5 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_6'] = x__semantic_risk__mutmut_6 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_7'] = x__semantic_risk__mutmut_7 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_8'] = x__semantic_risk__mutmut_8 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_9'] = x__semantic_risk__mutmut_9 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_10'] = x__semantic_risk__mutmut_10 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_11'] = x__semantic_risk__mutmut_11 # type: ignore # mutmut generated
mutants_x__semantic_risk__mutmut['x__semantic_risk__mutmut_12'] = x__semantic_risk__mutmut_12 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x_change_kind__mutmut)
def change_kind(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_orig(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_1(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None or new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_2(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is not None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_3(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_4(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "XXaddedXX"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_5(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "ADDED"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_6(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None or old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_7(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is not None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_8(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_9(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "XXremovedXX"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_10(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "REMOVED"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_11(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None or new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_12(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is not None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_13(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is not None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_14(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "XXidenticalXX"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_15(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "IDENTICAL"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_16(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = None
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_17(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old and "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_18(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "XXXX", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_19(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new and ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_20(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or "XXXX"
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_21(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old != new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_22(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "XXidenticalXX"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_23(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "IDENTICAL"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_24(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(None) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_25(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) != normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_26(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(None):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_27(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "XXcosmeticXX"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_28(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "COSMETIC"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_29(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(None, new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_30(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, None):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_31(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(new):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_32(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, ):
        return "semantic_risk"
    return "modified"


def x_change_kind__mutmut_33(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "XXsemantic_riskXX"
    return "modified"


def x_change_kind__mutmut_34(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "SEMANTIC_RISK"
    return "modified"


def x_change_kind__mutmut_35(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "XXmodifiedXX"


def x_change_kind__mutmut_36(old: str | None, new: str | None) -> str:
    """Kind of change independent of similarity: identical|cosmetic|modified|semantic_risk.

    `added`/`removed` are returned for one-sided changes. A near-identical pair
    with a changed number, negation, date, entity or modality is `semantic_risk`,
    never `identical`/`cosmetic`.
    """
    if old is None and new is not None:
        return "added"
    if new is None and old is not None:
        return "removed"
    if old is None and new is None:
        return "identical"
    old, new = old or "", new or ""
    if old == new:
        return "identical"
    if normalized_hash(old) == normalized_hash(new):
        return "cosmetic"
    if _semantic_risk(old, new):
        return "semantic_risk"
    return "MODIFIED"

mutants_x_change_kind__mutmut['_mutmut_orig'] = x_change_kind__mutmut_orig # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_1'] = x_change_kind__mutmut_1 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_2'] = x_change_kind__mutmut_2 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_3'] = x_change_kind__mutmut_3 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_4'] = x_change_kind__mutmut_4 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_5'] = x_change_kind__mutmut_5 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_6'] = x_change_kind__mutmut_6 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_7'] = x_change_kind__mutmut_7 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_8'] = x_change_kind__mutmut_8 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_9'] = x_change_kind__mutmut_9 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_10'] = x_change_kind__mutmut_10 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_11'] = x_change_kind__mutmut_11 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_12'] = x_change_kind__mutmut_12 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_13'] = x_change_kind__mutmut_13 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_14'] = x_change_kind__mutmut_14 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_15'] = x_change_kind__mutmut_15 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_16'] = x_change_kind__mutmut_16 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_17'] = x_change_kind__mutmut_17 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_18'] = x_change_kind__mutmut_18 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_19'] = x_change_kind__mutmut_19 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_20'] = x_change_kind__mutmut_20 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_21'] = x_change_kind__mutmut_21 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_22'] = x_change_kind__mutmut_22 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_23'] = x_change_kind__mutmut_23 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_24'] = x_change_kind__mutmut_24 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_25'] = x_change_kind__mutmut_25 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_26'] = x_change_kind__mutmut_26 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_27'] = x_change_kind__mutmut_27 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_28'] = x_change_kind__mutmut_28 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_29'] = x_change_kind__mutmut_29 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_30'] = x_change_kind__mutmut_30 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_31'] = x_change_kind__mutmut_31 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_32'] = x_change_kind__mutmut_32 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_33'] = x_change_kind__mutmut_33 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_34'] = x_change_kind__mutmut_34 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_35'] = x_change_kind__mutmut_35 # type: ignore # mutmut generated
mutants_x_change_kind__mutmut['x_change_kind__mutmut_36'] = x_change_kind__mutmut_36 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut: MutantDict = {}  # type: ignore # mutmut generated


@_mutmut_mutated(mutants_x_classify_change__mutmut)
async def classify_change(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_orig(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_1(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None or new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_2(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is not None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_3(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_4(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(None, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_5(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind=None)
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_6(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_7(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, )
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_8(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="XXaddedXX")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_9(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="ADDED")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_10(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None or old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_11(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is not None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_12(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_13(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(None, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_14(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind=None)
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_15(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_16(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, )
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_17(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="XXremovedXX")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_18(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="REMOVED")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_19(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None or new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_20(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is not None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_21(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_22(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(None, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_23(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind=None)

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_24(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_25(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, )

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_26(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="XXidenticalXX")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_27(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="IDENTICAL")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_28(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = None
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_29(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text and ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_30(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or "XXXX"
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_31(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = None

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_32(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text and ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_33(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or "XXXX"

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_34(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = None
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_35(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(None, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_36(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, None)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_37(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_38(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, )
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_39(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(None) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_40(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) != normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_41(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(None):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_42(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(None, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_43(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=None)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_44(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_45(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, )

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_46(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(None, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_47(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, None):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_48(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_49(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, ):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_50(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(None, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_51(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=None)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_52(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_53(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, )

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_54(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = None
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_55(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(None, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_56(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, None)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_57(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_58(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, )
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_59(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = None

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_60(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(None, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_61(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, None)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_62(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_63(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, )

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_64(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = None
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_65(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" or nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_66(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status != "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_67(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "XXokXX" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_68(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "OK" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_69(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status != "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_70(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "XXokXX"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_71(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "OK"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_72(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = None
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_73(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" or nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_74(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available or nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_75(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label != "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_76(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "XXentailmentXX" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_77(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "ENTAILMENT" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_78(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label != "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_79(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "XXentailmentXX"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_80(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "ENTAILMENT"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_81(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = None

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_82(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if (reformulated) and False
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_83(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if (reformulated) or True
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_84(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=None,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_85(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=None,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_86(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_87(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_88(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_89(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_90(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=None,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_91(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status=None,
    )


async def x_classify_change__mutmut_92(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_93(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_94(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_95(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_96(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_97(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_98(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_99(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        )


async def x_classify_change__mutmut_100(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if (nli_available) and False else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_101(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if (nli_available) or True else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_102(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if (nli_available) and False else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_103(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if (nli_available) or True else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_104(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if (nli_available) and False else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_105(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if (nli_available) or True else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_106(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if (nli_available) and False else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_107(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if (nli_available) or True else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_108(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if (nli_available) and False else "unavailable",
    )


async def x_classify_change__mutmut_109(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if (nli_available) or True else "unavailable",
    )


async def x_classify_change__mutmut_110(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="XXokXX" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_111(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="OK" if nli_available else "unavailable",
    )


async def x_classify_change__mutmut_112(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "XXunavailableXX",
    )


async def x_classify_change__mutmut_113(
    old_text: str | None,
    new_text: str | None,
    nli: NLIClassifier,
) -> ChangeClassification:
    """Classify a single aligned (or added/removed) section change."""
    # 1. Added / removed.
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # 2. Identical normalized content (same hash) -> inalterada.
    kind = change_kind(old, new)
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind=kind)

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if signatures_differ(old, new):
        return ChangeClassification(ChangeType.ALTERADA_NO_SIGNIFICADO, change_kind=kind)

    # 4. NLI bidirectional.
    nli_ab = await nli.predict(old, new)
    nli_ba = await nli.predict(new, old)

    nli_available = nli_ab.nli_status == "ok" and nli_ba.nli_status == "ok"
    reformulated = nli_available and nli_ab.label == "entailment" and nli_ba.label == "entailment"
    change_type = (
        ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        if reformulated
        else ChangeType.ALTERADA_NO_SIGNIFICADO
    )

    return ChangeClassification(
        change_type=change_type,
        change_kind=kind,
        nli_ab=nli_ab.label if nli_available else None,
        nli_ba=nli_ba.label if nli_available else None,
        nli_ab_score=nli_ab.score if nli_available else None,
        nli_ba_score=nli_ba.score if nli_available else None,
        nli_available=nli_available,
        nli_status="ok" if nli_available else "UNAVAILABLE",
    )

mutants_x_classify_change__mutmut['_mutmut_orig'] = x_classify_change__mutmut_orig # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_1'] = x_classify_change__mutmut_1 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_2'] = x_classify_change__mutmut_2 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_3'] = x_classify_change__mutmut_3 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_4'] = x_classify_change__mutmut_4 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_5'] = x_classify_change__mutmut_5 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_6'] = x_classify_change__mutmut_6 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_7'] = x_classify_change__mutmut_7 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_8'] = x_classify_change__mutmut_8 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_9'] = x_classify_change__mutmut_9 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_10'] = x_classify_change__mutmut_10 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_11'] = x_classify_change__mutmut_11 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_12'] = x_classify_change__mutmut_12 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_13'] = x_classify_change__mutmut_13 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_14'] = x_classify_change__mutmut_14 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_15'] = x_classify_change__mutmut_15 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_16'] = x_classify_change__mutmut_16 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_17'] = x_classify_change__mutmut_17 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_18'] = x_classify_change__mutmut_18 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_19'] = x_classify_change__mutmut_19 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_20'] = x_classify_change__mutmut_20 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_21'] = x_classify_change__mutmut_21 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_22'] = x_classify_change__mutmut_22 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_23'] = x_classify_change__mutmut_23 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_24'] = x_classify_change__mutmut_24 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_25'] = x_classify_change__mutmut_25 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_26'] = x_classify_change__mutmut_26 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_27'] = x_classify_change__mutmut_27 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_28'] = x_classify_change__mutmut_28 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_29'] = x_classify_change__mutmut_29 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_30'] = x_classify_change__mutmut_30 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_31'] = x_classify_change__mutmut_31 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_32'] = x_classify_change__mutmut_32 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_33'] = x_classify_change__mutmut_33 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_34'] = x_classify_change__mutmut_34 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_35'] = x_classify_change__mutmut_35 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_36'] = x_classify_change__mutmut_36 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_37'] = x_classify_change__mutmut_37 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_38'] = x_classify_change__mutmut_38 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_39'] = x_classify_change__mutmut_39 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_40'] = x_classify_change__mutmut_40 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_41'] = x_classify_change__mutmut_41 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_42'] = x_classify_change__mutmut_42 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_43'] = x_classify_change__mutmut_43 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_44'] = x_classify_change__mutmut_44 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_45'] = x_classify_change__mutmut_45 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_46'] = x_classify_change__mutmut_46 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_47'] = x_classify_change__mutmut_47 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_48'] = x_classify_change__mutmut_48 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_49'] = x_classify_change__mutmut_49 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_50'] = x_classify_change__mutmut_50 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_51'] = x_classify_change__mutmut_51 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_52'] = x_classify_change__mutmut_52 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_53'] = x_classify_change__mutmut_53 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_54'] = x_classify_change__mutmut_54 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_55'] = x_classify_change__mutmut_55 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_56'] = x_classify_change__mutmut_56 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_57'] = x_classify_change__mutmut_57 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_58'] = x_classify_change__mutmut_58 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_59'] = x_classify_change__mutmut_59 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_60'] = x_classify_change__mutmut_60 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_61'] = x_classify_change__mutmut_61 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_62'] = x_classify_change__mutmut_62 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_63'] = x_classify_change__mutmut_63 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_64'] = x_classify_change__mutmut_64 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_65'] = x_classify_change__mutmut_65 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_66'] = x_classify_change__mutmut_66 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_67'] = x_classify_change__mutmut_67 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_68'] = x_classify_change__mutmut_68 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_69'] = x_classify_change__mutmut_69 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_70'] = x_classify_change__mutmut_70 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_71'] = x_classify_change__mutmut_71 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_72'] = x_classify_change__mutmut_72 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_73'] = x_classify_change__mutmut_73 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_74'] = x_classify_change__mutmut_74 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_75'] = x_classify_change__mutmut_75 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_76'] = x_classify_change__mutmut_76 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_77'] = x_classify_change__mutmut_77 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_78'] = x_classify_change__mutmut_78 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_79'] = x_classify_change__mutmut_79 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_80'] = x_classify_change__mutmut_80 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_81'] = x_classify_change__mutmut_81 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_82'] = x_classify_change__mutmut_82 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_83'] = x_classify_change__mutmut_83 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_84'] = x_classify_change__mutmut_84 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_85'] = x_classify_change__mutmut_85 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_86'] = x_classify_change__mutmut_86 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_87'] = x_classify_change__mutmut_87 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_88'] = x_classify_change__mutmut_88 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_89'] = x_classify_change__mutmut_89 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_90'] = x_classify_change__mutmut_90 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_91'] = x_classify_change__mutmut_91 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_92'] = x_classify_change__mutmut_92 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_93'] = x_classify_change__mutmut_93 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_94'] = x_classify_change__mutmut_94 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_95'] = x_classify_change__mutmut_95 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_96'] = x_classify_change__mutmut_96 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_97'] = x_classify_change__mutmut_97 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_98'] = x_classify_change__mutmut_98 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_99'] = x_classify_change__mutmut_99 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_100'] = x_classify_change__mutmut_100 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_101'] = x_classify_change__mutmut_101 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_102'] = x_classify_change__mutmut_102 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_103'] = x_classify_change__mutmut_103 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_104'] = x_classify_change__mutmut_104 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_105'] = x_classify_change__mutmut_105 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_106'] = x_classify_change__mutmut_106 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_107'] = x_classify_change__mutmut_107 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_108'] = x_classify_change__mutmut_108 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_109'] = x_classify_change__mutmut_109 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_110'] = x_classify_change__mutmut_110 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_111'] = x_classify_change__mutmut_111 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_112'] = x_classify_change__mutmut_112 # type: ignore # mutmut generated
mutants_x_classify_change__mutmut['x_classify_change__mutmut_113'] = x_classify_change__mutmut_113 # type: ignore # mutmut generated


__all__ = [
    "ChangeClassification",
    "ChangeType",
    "classify_change",
    "extract_negations",
    "extract_numbers_and_dates",
    "normalize_text",
    "normalized_hash",
    "signatures_differ",
]

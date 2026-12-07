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


def normalized_hash(text: str) -> str:
    """SHA-256 of normalized text (used to detect `inalterada`)."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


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


def extract_negations(text: str) -> list[str]:
    """Extract negation markers (lowercased)."""
    return [m.group(0).lower() for m in _NEGATION_RE.finditer(text)]


def _canonical_number(token: str) -> str:
    """Canonical string form of a numeric token for comparison."""
    return token.strip().lower().replace(",", ".").rstrip("ºª°%")


def _numeric_key(tokens: list[str]) -> list[str]:
    """Sorted canonical numeric tokens for equality comparison."""
    return sorted(_canonical_number(t) for t in tokens)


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


def extract_modalities(text: str) -> list[str]:
    """Modality markers (lowercased) present in `text`."""
    return sorted({m.group(0).lower() for m in _MODALITY_RE.finditer(text)})


_ENTITY_WORD = re.compile(r"[A-ZÀ-Ý][\wÀ-ÿ]+")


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


def _semantic_risk(old: str, new: str) -> bool:
    """True if numbers/dates/negations/modality/entities changed."""
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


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

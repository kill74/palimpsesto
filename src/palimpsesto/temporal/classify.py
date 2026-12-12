"""Classification of section changes between document versions.

Taxonomy (`ChangeType`; output strings are PT-PT per PALIMPSESTO.md §F4):
`inalterada` (unchanged) | `adicionada` (added) | `removida` (removed)
| `alterada_no_significado` (meaning changed) |
`reformulada_mesmo_significado` (reworded, same meaning).

Rules, in precedence order (`classify_change`):

1. One-sided input -> `adicionada`/`removida` (both `None` ->
   `inalterada`); identical raw text -> `inalterada`.
2. Normalized-text sha256 identical -> `inalterada` (kind `cosmetic`:
   whitespace/markdown/case-only edits never count as semantic).
3. DETERMINISTIC signature rule: if the canonical numbers/dates
   (including number-words), the negation markers, or a distinguishing
   keyword pair (e.g. *úteis* vs *corridos*) differ between old and new,
   the change is ALWAYS `alterada_no_significado` — NLI is never
   consulted, because a flipped number/negation is decisive evidence
   that a model vote should not override.
4. Bidirectional NLI: `nli_ab = NLI(old -> new)`,
   `nli_ba = NLI(new -> old)`. Entailment in BOTH directions ->
   `reformulada_mesmo_significado`; anything else — including NLI
   unavailable (labels/scores then reported as `None` with
   `nli_status="unavailable"`) — falls back to the conservative
   `alterada_no_significado`.

Separately, `change_kind` (`identical`/`cosmetic`/`modified`/
`semantic_risk`/`added`/`removed`) flags risk independently of the
NLI outcome: a near-identical pair whose numbers/dates/negations,
modality (*pode* vs *não pode*), or capitalized entities changed is
`semantic_risk` even if NLI accepts it as a reformulation. Note the
asymmetry: modality/entity flips affect `change_kind` only, while
number/date/negation flips (rule 3) force the change type itself.

Performance invariant: `classify_change` computes each hash/signature
scan once and shares it across the identical/cosmetic/risk checks
(the standalone `change_kind()` helper recomputes its own scans).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
from functools import lru_cache

from palimpsesto.llm.nli import NLIClassifier

# --- Change types -------------------------------------------------------


class ChangeType(str, Enum):
    """Canonical change types; `.value` is the PT-PT output string.

    Members: `INALTERADA`, `ADICIONADA`, `REMOVIDA`,
    `ALTERADA_NO_SIGNIFICADO`, `REFORMULADA_MESMO_SIGNIFICADO` — see the
    module docstring for the precedence rules that select each value.
    """

    INALTERADA = "inalterada"
    ADICIONADA = "adicionada"
    REMOVIDA = "removida"
    ALTERADA_NO_SIGNIFICADO = "alterada_no_significado"
    REFORMULADA_MESMO_SIGNIFICADO = "reformulada_mesmo_significado"


@dataclass
class ChangeClassification:
    """Result of classifying one section change.

    `nli_ab`/`nli_ba` (and their scores) are the raw directional NLI
    labels/scores (old->new, new->old); they are `None` whenever NLI
    was unavailable or not consulted (added/removed/identical/
    signature-forced cases), with `nli_available`/`nli_status`
    recording which. `change_kind` is the similarity-independent risk
    grade described in the module docstring.
    """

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
        """Return the PT-PT output string for this classification."""
        return self.change_type.value


# --- Regexes ------------------------------------------------------------

# Numbers: integers + decimals (PT comma or EN dot) + optional ordinal
# suffix (º/ª/°) + optional %. PT thousands groups ("1.000.000") are a
# single token — without the first alternative "1.000.000" tokenized as
# "1.000" + "000". Number-words (PT) map to the same canonical digit
# strings (see `_NUMBER_WORDS`), so "dois dias" vs "2 dias" does not
# differ by signature. "um"/"uma" are deliberately absent: they are the
# indefinite articles, so counting them as the numeral 1 made any
# article swap ("um pedido" -> "o pedido") force a meaning-change.
_NUMBER_RE = re.compile(
    r"-?(?:\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)[ºª°]?%?"
)

_NUMBER_WORDS = {
    "zero": "0",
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


def _nfc(text: str) -> str:
    """NFC-normalize, skipping the pass for pure-ASCII text.

    ASCII is invariant under NFC, and `str.isascii` is a fast C scan,
    so the common no-accent case avoids a second full-text allocation
    per helper (classify ran ~12 of these per pair).
    """
    return text if text.isascii() else unicodedata.normalize("NFC", text)


def normalize_text(text: str) -> str:
    """Normalize text for hashing/comparison: trim, collapse, lower, de-format.

    NFC-normalizes first (so visually identical NFD text hashes equal),
    strips markdown emphasis/heading/code characters (`*`, `_`, backtick,
    `#`) anywhere in the text, collapses whitespace runs to single
    spaces, and lowercases — so purely cosmetic edits hash equal.

    Args:
        text: Input string.

    Returns:
        The normalized string.

    Example:
        >>> normalize_text("  Regulamento   de  *Férias* 22 dias ")
        'regulamento de férias 22 dias'
    """
    text = _nfc(text)
    return _WS_RE.sub(" ", _MD_FMT_RE.sub("", text).strip()).lower()


def normalized_hash(text: str) -> str:
    """Return the SHA-256 hex digest of `normalize_text(text)`.

    Equal hashes are the `inalterada` test in `classify_change`: two
    sections whose normalized forms match differ at most cosmetically.

    Args:
        text: Raw section text.

    Returns:
        64-character lowercase hex digest of the UTF-8 normalized text.
    """
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def extract_numbers_and_dates(text: str) -> list[str]:
    """Extract numeric and date tokens for signature/grounding checks.

    Args:
        text: Raw text to scan.

    Returns:
        Tokens with duplicates removed (first occurrence kept), in
        *grouped* order — ISO dates, then DMY dates, then bare numbers,
        then number-words — NOT textual order. Dates are extracted
        first and scrubbed before the bare-number scan so their digits
        are not double-counted as plain numbers. Bare numbers keep
        their literal form (PT comma preserved); number-words are
        replaced by their canonical digit string (e.g. `dois` -> `"2"`).
        Callers comparing token sets should canonicalize via
        `_numeric_key`; callers checking literal grounding (see
        `summarize.verify_summary_grounded`) rely on the literal forms.
        Input is NFC-normalized first so accented tokens compare equal
        regardless of the source file's encoding form.
    """
    text = _nfc(text)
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
    """Extract negation markers from text, lowercased, in textual order.

    Args:
        text: Raw text to scan.

    Returns:
        One entry per match (duplicates kept — `signatures_differ`
        compares the sorted list, so both identity and count matter).
        Markers are PT-PT + EN (`não`, `nunca`, `sem`, `nenhum`, `not`,
        `never`, ...) matched on word boundaries; note the bare marker
        `no` also matches the Portuguese contraction *no* ("in the"),
        a known false-positive source accepted by the signature rule.
    """
    text = _nfc(text)
    return [m.group(0).lower() for m in _NEGATION_RE.finditer(text)]


_DATE_ISO_TOKEN_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_DATE_DMY_TOKEN_RE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
_PT_THOUSANDS_RE = re.compile(r"^-?\d{1,3}(?:\.\d{3})+(?:,\d+)?$")
_EN_THOUSANDS_RE = re.compile(r"^-?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")


@lru_cache(maxsize=8192)
def _canonical_number(token: str) -> str:
    """Canonicalize a numeric/date token for equality comparison.

    Lowercases, strips a trailing ordinal/percent suffix, and normalizes
    equivalent spellings to one form: PT decimal comma -> dot
    (`"22,5%"` == `"22.5"` == `"22,5º"`), PT thousands separators removed
    (`"1.000"` == `"1000"`), leading zeros / trailing decimal zeros
    dropped (`"007"` == `"7"`, `"22.50"` == `"22.5"`), and dates parsed
    to zero-padded ISO so `"01/09/2024"`, `"1/9/2024"` and `"2024-9-1"`
    all canonicalize to `"2024-09-01"`. Without this, equivalent
    formats looked like different values and forced false
    meaning-changed / numeric-conflict verdicts. By design `"50%"`
    equals `"50"`; the percent sign is not part of the signature.
    """
    t = token.strip().lower().rstrip("ºª°%")
    # Plain-integer fast path first: the overwhelmingly common token
    # shape skips the date/thousands regexes below entirely (string
    # surgery equivalent to Decimal normalize formatting, signed zero
    # preserved as "-0"). Separators/dates cannot be all-digits, so
    # this ordering does not change any other token's handling.
    neg = t.startswith("-")
    body = t[1:] if neg else t
    if body.isdigit():
        stripped = body.lstrip("0") or "0"
        return f"-{stripped}" if neg else stripped
    # Format-only canonicalization (no range validation): even invalid
    # dates like 31/02 canonicalize consistently across DMY/ISO forms,
    # so equivalent spellings still compare equal.
    m = _DATE_ISO_TOKEN_RE.match(t)
    if m:
        year, month, day = (int(g) for g in m.groups())
        return f"{year:04d}-{month:02d}-{day:02d}"
    m = _DATE_DMY_TOKEN_RE.match(t)
    if m:
        day, month, year = (int(g) for g in m.groups())
        return f"{year:04d}-{month:02d}-{day:02d}"
    if _EN_THOUSANDS_RE.match(t):
        t = t.replace(",", "")
    elif _PT_THOUSANDS_RE.match(t):
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", ".")
    # Decimal fast path (integer fast path ran above): trailing
    # fraction zeros dropped, equivalent to Decimal normalize
    # formatting without constructing a Decimal per token.
    body = t[1:] if neg else t
    if body.count(".") == 1:
        int_part, frac_part = body.split(".")
        if int_part.isdigit() and frac_part.isdigit():
            int_part = int_part.lstrip("0") or "0"
            frac_part = frac_part.rstrip("0")
            core = int_part if not frac_part else f"{int_part}.{frac_part}"
            return f"-{core}" if neg else core
    try:
        return format(Decimal(t).normalize(), "f")
    except InvalidOperation:
        return t


@lru_cache(maxsize=64)
def _fold_negation(token: str) -> str:
    """Accent-fold a negation marker (``não`` == ``nao`` for signatures).

    Markers come from a small fixed vocabulary, so the NFKD pass is
    cached per distinct token.
    """
    decomposed = unicodedata.normalize("NFKD", token)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _numeric_key(tokens: list[str]) -> list[str]:
    """Sorted canonical numeric tokens, for order-insensitive equality.

    Args:
        tokens: Raw tokens from `extract_numbers_and_dates`.

    Returns:
        Sorted list of `_canonical_number` forms; two texts have the
        same numeric signature iff their keys are equal lists.
    """
    return sorted(_canonical_number(t) for t in tokens)


def signatures_differ(old: str, new: str) -> bool:
    """Return True iff the deterministic signature differs between texts.

    The signature is: canonical numbers/dates (sorted `_numeric_key`
    over `extract_numbers_and_dates`, so PT comma vs EN dot and
    digit vs number-word forms compare equal), the sorted negation
    markers (identity *and* count), and the distinguishing keyword
    pairs. Any difference forces `alterada_no_significado` in
    `classify_change` without consulting NLI.

    Args:
        old: Old section text.
        new: New section text.

    Returns:
        True if any signature component differs.
    """
    old_nums = _numeric_key(extract_numbers_and_dates(old))
    new_nums = _numeric_key(extract_numbers_and_dates(new))
    if old_nums != new_nums:
        return True

    old_neg = sorted(_fold_negation(t) for t in extract_negations(old))
    new_neg = sorted(_fold_negation(t) for t in extract_negations(new))
    if len(old_neg) != len(new_neg):
        return True
    if old_neg != new_neg:
        return True
    return _distinguishing_keywords_differ(old, new)


def _distinguishing_keywords_differ(old: str, new: str) -> bool:
    """Detect a meaning flip between paired keywords when numbers match.

    Args:
        old: Old section text (lowercased internally).
        new: New section text (lowercased internally).

    Returns:
        True when one text uses one side of a `_DISTINGUISHING_PAIRS`
        pair (e.g. *úteis* "working days") and the other uses the
        opposite side (*corridos* "calendar days") — a case where the
        numeric signature is unchanged yet the meaning flips.
    """
    old_l = _nfc(old).lower()
    new_l = _nfc(new).lower()

    def _has_keyword(text: str, keywords: set[str]) -> bool:
        """True when any keyword appears as a whole word in ``text``."""
        # Word-boundary match: "úteis" must not fire inside "inúteis".
        # The C substring scan runs first: a whole-word hit implies the
        # substring, so absent keywords never pay for a regex search
        # over the full text.
        return any(
            k in text and re.search(rf"(?<!\w){re.escape(k)}(?!\w)", text) is not None
            for k in keywords
        )

    for group_x, group_y in _DISTINGUISHING_PAIRS:
        if (_has_keyword(old_l, group_x) and _has_keyword(new_l, group_y)) or (
            _has_keyword(old_l, group_y) and _has_keyword(new_l, group_x)
        ):
            return True
    return False


# Modality vocabulary (PT-PT): permission/obligation flips (*pode* vs
# *não pode*, *é permitido* vs *é proibido*) are semantic risks even at
# high similarity — they grade `change_kind` but do not by themselves
# force `alterada_no_significado` (only the number/date/negation
# signature does).
_MODALITY_RE = re.compile(
    r"\b(não pode|não deve|pode|podem|deve|devem|é proibido|é permitido|é obrigatório|"
    r"é opcional|proibido|permitido|obrigatório|opcional)\b",
    re.IGNORECASE,
)
# Capitalized tokens that are not entities (sentence starters / function words).
_ENTITY_STOP = {
    "o",
    "a",
    "os",
    "as",
    "um",
    "uma",
    "de",
    "da",
    "do",
    "das",
    "dos",
    "em",
    "no",
    "na",
    "nos",
    "nas",
    "este",
    "esta",
    "esse",
    "essa",
    "qual",
    "quais",
    "segundo",
    "se",
    "não",
    "e",
    "ou",
    "para",
    "por",
    "com",
    "que",
    "artigo",
    "secção",
    "versão",
}


def extract_modalities(text: str) -> list[str]:
    """Return the distinct modality markers present in `text`, sorted.

    Args:
        text: Raw text to scan.

    Returns:
        Sorted lowercased set of matched markers (*pode*, *não deve*,
        *é proibido*, ...). Comparing these sets between old and new
        grades `change_kind` as `semantic_risk`.
    """
    text = _nfc(text)
    return sorted({m.group(0).lower() for m in _MODALITY_RE.finditer(text)})


_ENTITY_WORD = re.compile(r"[A-ZÀ-Ý][\wÀ-ÿ]+")


def _entity_tokens(text: str) -> set[str]:
    """Capitalized non-stopword tokens (a coarse named-entity signal).

    Args:
        text: Raw text to scan.

    Returns:
        Set of capitalized tokens not in `_ENTITY_STOP`. A token
        immediately following start-of-text or `.!?` is treated as
        sentence-initial capitalization and skipped, so ordinary
        sentence starts do not register as entities. Any change in
        this set between old and new grades `semantic_risk`.
    """
    text = _nfc(text)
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
    """Return True iff any risk-bearing signature changed between texts.

    Combines the deterministic signature (`signatures_differ`:
    numbers/dates/negations/keyword pairs) with modality flips and
    capitalized-entity changes. Used by the standalone `change_kind()`
    helper; `classify_change` inlines the same checks over its
    single-computed scans.

    Args:
        old: Old section text.
        new: New section text.

    Returns:
        True when the pair is at semantic risk (grade `semantic_risk`).
    """
    if signatures_differ(old, new):
        return True
    if extract_modalities(old) != extract_modalities(new):
        return True
    return _entity_tokens(old) != _entity_tokens(new)


def change_kind(old: str | None, new: str | None) -> str:
    """Grade a change independently of similarity/NLI outcome.

    Args:
        old: Old section text, or `None` if the section is new.
        new: New section text, or `None` if the section disappeared.

    Returns:
        One of `added`/`removed` (one-sided), `identical` (raw-equal,
        or both `None`), `cosmetic` (normalized-hash equal),
        `semantic_risk` (numbers/dates/negations, modality, or
        entities changed), or `modified` (anything else). A
        near-identical pair with a changed number, negation, date,
        entity or modality is `semantic_risk`, never
        `identical`/`cosmetic` — the grade is deliberately stricter
        than textual similarity.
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
    """Classify one aligned (or added/removed) section change.

    Applies the precedence rules in the module docstring: one-sided
    and identical/cosmetic cases short-circuit; a differing
    deterministic signature forces `alterada_no_significado` without
    NLI; otherwise bidirectional NLI decides, with entailment in both
    directions required for `reformulada_mesmo_significado` and any
    other outcome (including NLI unavailable, reported via
    `nli_available=False`/`nli_status="unavailable"` with labels and
    scores nulled) conservatively yielding
    `alterada_no_significado`. Hash and signature scans are computed
    once here and shared by the cosmetic and risk checks.

    Args:
        old_text: Old section text, or `None` if added.
        new_text: New section text, or `None` if removed.
        nli: NLI classifier used only on the non-signature path
            (two `predict` calls: old->new and new->old).

    Returns:
        `ChangeClassification` with the PT-PT change type, the
        similarity-independent `change_kind` grade, and (only when NLI
        ran and was available) the directional labels/scores.
    """
    # 1. Added / removed (both-None is the degenerate identical case).
    if old_text is None and new_text is not None:
        return ChangeClassification(ChangeType.ADICIONADA, change_kind="added")
    if new_text is None and old_text is not None:
        return ChangeClassification(ChangeType.REMOVIDA, change_kind="removed")
    if old_text is None and new_text is None:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")

    old = old_text or ""
    new = new_text or ""

    # Hash + signature scans are computed once and shared by the identical,
    # cosmetic and semantic-risk checks below (previously each helper
    # recomputed them, costing 2-3 full-text regex passes per section).
    # 2. Identical normalized content (same hash) -> inalterada.
    if old == new:
        return ChangeClassification(ChangeType.INALTERADA, change_kind="identical")
    if normalized_hash(old) == normalized_hash(new):
        return ChangeClassification(ChangeType.INALTERADA, change_kind="cosmetic")
    sig_differ = signatures_differ(old, new)
    kind = (
        "semantic_risk"
        if sig_differ
        or extract_modalities(old) != extract_modalities(new)
        or _entity_tokens(old) != _entity_tokens(new)
        else "modified"
    )

    # 3. Deterministic regex signatures -> always alterada_no_significado.
    if sig_differ:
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

"""SYNTHETIC-CONTROL known-truth generator (LS3).

Builds contradiction/neutral controls from real sentences with deterministic,
hand-authored PT-PT transform rules. Controls are mixed blind; the annotator
never sees a control marker. Labels use the exact contradiction/entailment/
neutral vocabulary of `benchmark/annotation_guidelines.md`.
"""

from __future__ import annotations

import random
import re

CONTROL_KINDS = (
    "number_swap",
    "date_shift",
    "negation_flip",
    "modality_flip",
    "whitespace_neutral",
    "nfc_neutral",
    "line_wrap_neutral",
    "unrelated",
)

_NUMBER = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")
_DATE = re.compile(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b")
_MONTH = re.compile(
    r"\b(janeiro|fevereiro|março|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\b",
    re.IGNORECASE,
)
# Minimal, grammar-preserving PT-PT negation insertion.
_NEGATABLE = re.compile(r"\b(é|foi|são|tem|temos|pode|deve|existe|há|foi|é)\b", re.IGNORECASE)
_MODALITY_PAIRS = [
    (re.compile(r"\bpode\b", re.IGNORECASE), "deve"),
    (re.compile(r"\bdeve\b", re.IGNORECASE), "pode"),
    (re.compile(r"\bé proibido\b", re.IGNORECASE), "é permitido"),
    (re.compile(r"\bé permitido\b", re.IGNORECASE), "é proibido"),
    (re.compile(r"\bé obrigatório\b", re.IGNORECASE), "é opcional"),
    (re.compile(r"\bé opcional\b", re.IGNORECASE), "é obrigatório"),
]


def _is_clean_prose(s: str) -> bool:
    """Require clean PT prose: no wiki syntax/tables/codes, has a verb-like, length."""
    if len(s) < 15 or len(s) > 300:
        return False
    if any(ch in s for ch in "|{}[]<>=") or "http" in s or "Categoria" in s or "Ficheiro" in s:
        return False
    if re.search(r"\b[a-z]{2,3}:", s):  # interwiki
        return False
    if not re.search(r"[a-zà-ÿ]", s):  # needs lowercase
        return False
    return not re.fullmatch(r"[\d\s.,;:%-]+", s)  # not pure numeric


def _clean_sentence(s: str) -> str:
    """Reduce wiki/markdown noise; keep clean PT prose for controls."""
    t = re.sub(r"<!--.*?-->", " ", s, flags=re.DOTALL)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"\[\[(?:[^|\]]+\|)?([^\]]+)\]\]", r"\1", t)
    t = re.sub(r"\{\{[^{}]*\}\}", " ", t)
    t = re.sub(r"^#+\s*", "", t, flags=re.MULTILINE)
    t = re.sub(r"^\*+\s*", "", t, flags=re.MULTILINE)
    t = t.replace("==", " ").replace("Categoria:", " ").replace("Ficheiro:", " ")
    t = re.sub(r"\{\|.*?\|\}", " ", t, flags=re.DOTALL)  # wiki tables
    t = re.sub(r"\[[^\]]*\]", " ", t)  # bare [..] refs
    t = re.sub(r"\b[a-z]{2,3}:[\wÀ-ÿ-]+", " ", t)  # interwiki xx:Name
    return re.sub(r"\s+", " ", t).strip()


def _flip_number(s: str) -> str | None:
    for m in _NUMBER.finditer(s):
        token = m.group()
        if _DATE.fullmatch(token):
            continue  # dates are handled by date_shift, not number_swap
        # skip digits embedded in identifiers / urls / codes
        prev = s[m.start() - 1] if m.start() > 0 else " "
        nxt = s[m.end()] if m.end() < len(s) else " "
        if prev.isalnum() or nxt.isalnum():
            continue
        window = s[max(0, m.start() - 14): m.start()].lower()
        if any(h in window for h in ("mais de", "menos de", "cerca de", "aproximadamente", "até", "pelo menos")):
            continue  # hedged assertion: numeric swap would not be a sound contradiction
        # skip 4-digit years that look like dates
        if re.fullmatch(r"\d{4}", token) and re.search(r"de|em|,", window):
            continue
        is_pct = token.endswith("%")
        body = token[:-1] if is_pct else token
        # PT formatting: dots = thousands separators, comma = decimal (e.g. 39.000, 1,5)
        norm = body
        if "." in norm and "," in norm:
            norm = norm.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", norm):
            norm = norm.replace(".", "")  # thousands
        elif "," in norm and "." not in norm:
            norm = norm.replace(",", ".")
        try:
            value = float(norm)
        except ValueError:
            continue
        new = str(int(value) + 3) if value.is_integer() else repr(round(value + 1.0, 4))
        if is_pct:
            new += "%"
        return s[: m.start()] + new + s[m.end() :]
    return None


def _flip_date(s: str) -> str | None:
    m = _DATE.search(s) or _MONTH.search(s)
    if not m:
        return None
    if _MONTH.search(s) and not _DATE.search(s):
        months = [
            "janeiro",
            "fevereiro",
            "março",
            "abril",
            "maio",
            "junho",
            "julho",
            "agosto",
            "setembro",
            "outubro",
            "novembro",
            "dezembro",
        ]
        low = m.group().lower()
        new = months[(months.index(low) + 1) % 12]
        return s[: m.start()] + new + s[m.end() :]
    parts = re.split(r"[-/]", m.group())
    parts[0] = str((int(parts[0]) % 28) + 1).zfill(len(parts[0]))
    sep = "/" if "/" in m.group() else "-"
    return s[: m.start()] + sep.join(parts) + s[m.end() :]


def _flip_negation(s: str) -> str | None:
    low = s.lower()
    if " não " in f" {low} " or low.startswith("não ") or " nunca " in f" {low} ":
        # remove an existing negation (grammar-preserving where simple)
        if " não " in f" {low} ":
            return s.replace("não ", "", 1).replace("Não ", "", 1)
        if low.startswith("não "):
            return s[4:]
        return s.replace("nunca", "sempre", 1)
    m = _NEGATABLE.search(s)
    if not m:
        return None
    word = m.group()
    insertion = "não " + word
    return s[: m.start()] + insertion + s[m.end() :]


def _flip_modality(s: str) -> str | None:
    for pattern, repl in _MODALITY_PAIRS:
        if pattern.search(s):
            return pattern.sub(repl, s, count=1)
    return None


def _nfc(s: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFC", s)


def build_controls(sentences: list[str], seed: int = 42) -> list[dict[str, object]]:
    """Build known-truth controls from real sentences (SYNTHETIC-CONTROL)."""
    rng = random.Random(seed)
    pool = [c for c in (_clean_sentence(s) for s in sentences) if _is_clean_prose(c)]
    controls: list[dict[str, object]] = []

    def add(kind: str, premise: str, hypothesis: str, gold_label: str) -> None:
        if not premise or not hypothesis or premise == hypothesis:
            return
        controls.append(
            {
                "id": f"ctrl-{kind}-{len(controls) + 1:03d}",
                "premise": premise,
                "hypothesis": hypothesis,
                "gold_label": gold_label,
                "label_source": "constructed",
                "control_label": "SYNTHETIC-CONTROL",
                "synthetic_control": True,
                "control_kind": kind,
                "synthetic": True,
            }
        )

    for s in pool:
        if len(controls) >= 200:
            break
        flipped = _flip_number(s)
        if flipped:
            add("number_swap", s, flipped, "contradiction")
        flipped = _flip_date(s)
        if flipped:
            add("date_shift", s, flipped, "contradiction")
        flipped = _flip_negation(s)
        if flipped:
            add("negation_flip", s, flipped, "contradiction")
        flipped = _flip_modality(s)
        if flipped:
            add("modality_flip", s, flipped, "contradiction")
        # no-contradiction controls
        add(
            "whitespace_neutral", s, re.sub(r"\s+", " ", s.replace("  ", " ")).strip(), "entailment"
        )
        add("nfc_neutral", s, _nfc(s), "entailment")

    # line-wrap neutral: wrap a long sentence across a newline
    for s in pool:
        if len(s) > 40:
            cut = len(s) // 2
            add("line_wrap_neutral", s, s[:cut] + "\n" + s[cut:], "entailment")
            break

    # unrelated neutral: pair sentence with another from a different position
    if len(pool) >= 2:
        for i in range(min(10, len(pool) - 1)):
            add("unrelated", pool[i], pool[-1 - i], "neutral")

    rng.shuffle(controls)
    return controls


def mix_blind(
    items: list[dict[str, object]], controls: list[dict[str, object]], *, rate: float, seed: int
) -> tuple[list[dict[str, object]], set[str]]:
    """Mix controls blind into a batch; strip all control markers.

    Returns:
        (batch, control_ids): `control_ids` are the injected control ids;
        annotator-visible fields contain no control marker.
    """
    rng = random.Random(seed)
    k = int(len(items) * rate)
    chosen = list(controls)
    rng.shuffle(chosen)
    chosen = chosen[: max(1, k)]
    control_ids = {str(c["id"]) for c in chosen}
    batch = [dict(i) for i in items] + [dict(c) for c in chosen]
    rng.shuffle(batch)
    out: list[dict[str, object]] = []
    for row in batch:
        visible = {kk: row[kk] for kk in ("id", "premise", "hypothesis") if kk in row}
        visible["premise"] = str(row.get("premise", ""))
        visible["hypothesis"] = str(row.get("hypothesis", ""))
        out.append(visible)
    return out, control_ids

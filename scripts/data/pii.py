"""PII scanner for fetched PT-PT text (DA1).

Detects e-mails, phone numbers, Portuguese NIF/NISS-like 9-digit numbers with
checksum validation, and IBANs. NIF checksum: sum(d_i * (9 - i)) for i in 0..7,
mod 11; 0 or 1 -> check digit 0, else 11 - remainder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE = re.compile(r"(?:\+351[\s-]*)?(?:9\d{2}[\s-]?\d{3}[\s-]?\d{3})")
_NINE_DIGITS = re.compile(r"\b\d{9}\b")
# PT IBAN: PT + 2 check digits + 21 account digits (25 chars total).
_IBAN = re.compile(r"\bPT\d{2}(?:[\s-]?\d{4}){5}[\s-]?\d\b")


@dataclass(frozen=True)
class PIIFlag:
    """A single PII finding: kind and the matched text."""

    kind: str
    value: str


def _nif_valid(value: str) -> bool:
    """Check the Portuguese NIF checksum for a 9-digit string."""
    digits = [int(c) for c in value]
    total = sum(d * (9 - i) for i, d in enumerate(digits[:8]))
    remainder = total % 11
    expected = 0 if remainder in (0, 1) else 11 - remainder
    return digits[8] == expected


def scan_pii(text: str) -> list[PIIFlag]:
    """Return PII findings in `text`; an empty list means clean.

    Args:
        text: The raw text to scan.

    Returns:
        A list of findings with kind (`email`, `phone`, `nif`, `iban`).
    """
    flags: list[PIIFlag] = []
    for match in _EMAIL.finditer(text):
        flags.append(PIIFlag("email", match.group()))
    for match in _PHONE.finditer(text):
        flags.append(PIIFlag("phone", match.group()))
    for match in _NINE_DIGITS.finditer(text):
        if _nif_valid(match.group()):
            flags.append(PIIFlag("nif", match.group()))
    for match in _IBAN.finditer(text):
        flags.append(PIIFlag("iban", match.group()))
    return flags

"""Forbidden-wording guard (LS8.4).

Docs must not claim human verification / gold / calibrated B8. A forbidden
phrase is allowed only when the surrounding lines explicitly discuss the
human-blocked, not-gold, proxy status.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCANNED = [
    ROOT / "README.md",
    ROOT / "README.pt-PT.md",
    ROOT / "docs/data/DATASHEET.md",
    ROOT / "docs/eval/RESULTS.md",
    ROOT / "docs/LIMITATIONS.md",
    ROOT / "docs/limitations.yaml",
]
FORBIDDEN = [
    re.compile(r"\bhuman[- ]verified\b", re.IGNORECASE),
    re.compile(r"\bmanually verified\b", re.IGNORECASE),
    re.compile(r"\bgold standard\b", re.IGNORECASE),
    re.compile(r"\bB8 (is )?complete\b", re.IGNORECASE),
    re.compile(r"\bcalibrated\b(?!\s*[=:]\s*proxy)", re.IGNORECASE),
    re.compile(r"\binter-annotator agreement\b", re.IGNORECASE),
]
# Explicit honesty markers permit discussion of the forbidden concept.
ALLOW = re.compile(
    r"(not|NOT|nunca|never|não|nao|forbidden|proibido|HUMAN-BLOCKED|blocked|pending|proxy|"
    r"SILVER|silver|constructed|zero|0/|sem |no )",
)


def test_forbidden_wording_only_in_honesty_context() -> None:
    """Every forbidden phrase must be negated/qualified nearby."""
    violations: list[str] = []
    for path in SCANNED:
        if not path.exists():
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            for pattern in FORBIDDEN:
                if not pattern.search(line):
                    continue
                window = "\n".join(lines[max(0, i - 2) : i + 3])
                if not ALLOW.search(window):
                    violations.append(f"{path.relative_to(ROOT)}:{i + 1}: {line.strip()[:120]}")
    assert not violations, "Forbidden wording without honesty context:\n" + "\n".join(violations)

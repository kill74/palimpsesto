"""Pattern-based secret scan of tracked files (CI + local).

Not an entropy scanner: it catches the common credential shapes. Files under
`data/`, binary blobs and test fixtures with obviously fake values are
skipped by path. Exit code 1 if anything is found (no `|| true`).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC |PGP )?PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("jwt_like", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    # This app's own credential shapes: a password embedded in a DB URL,
    # and quoted secret assignments (unquoted placeholders in docs and
    # tests stay clean).
    ("url_password", re.compile(r"://[^:\s/\"']+:([^@\s/\"']+)@")),
    (
        "secret_assignment",
        re.compile(
            r"(?i)(?:api[_-]?key|secret|password|passwd|token)\s*[:=]\s*['\"]([^'\"]{8,})['\"]"
        ),
    ),
)
SKIP_SUFFIXES = {".pyc", ".7z", ".bz2", ".gz", ".whl", ".png", ".jpg", ".pdf", ".lock"}

# Development/example credentials that appear all over this repo's docs,
# CI and tests BY DESIGN. Anything else matched above is a finding.
_PLACEHOLDER_VALUES = {
    "palimpsesto_dev",
    "migrator_dev",
    "app_dev",
    "changeme",
    "password",
    "Secret123!",
    "S3cure!Pass",
    "secret-key",
    "metrics-secret",
    "file-secret",
    "env-secret",
    "your-secret-key",
    "example",
    "x",
    "test",
    "replace_me",
    "migrator_password",
    "app_password",
    "secret_internal_detail_123",
    "super-secret",
    "correct-key",
    "secret",
    "winner-tok",
    "s3cret-key",
    "reader-key",
    "wrong-key",
    "p",
}


def _is_placeholder(value: str) -> bool:
    lowered = value.lower()
    return (
        value in _PLACEHOLDER_VALUES
        or lowered in _PLACEHOLDER_VALUES
        or value.startswith("<")
        or lowered == "example"
        or lowered.endswith(".example")
        or lowered.startswith(("http://", "https://"))
    )


def scan_text(text: str) -> list[tuple[str, int]]:
    """Return (kind, line_number) for each secret-like match in `text`."""
    findings: list[tuple[str, int]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in PATTERNS:
            for match in pattern.finditer(line):
                if match.groups() and _is_placeholder(match.group(1)):
                    continue
                findings.append((kind, lineno))
                break
    return findings


def tracked_files(root: Path) -> list[Path]:
    """List files tracked by git (never untracked/gitignored data)."""
    result = subprocess.run(  # noqa: S603
        ["git", "-C", str(root), "ls-files", "-z"],  # noqa: S607
        check=True,
        capture_output=True,
    )
    return [root / name for name in result.stdout.decode().split("\0") if name]


def scan(root: Path) -> list[str]:
    """Scan tracked files; return human-readable findings."""
    problems: list[str] = []
    for path in tracked_files(root):
        if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
            continue
        try:
            # Undecodable files are scanned lossily instead of skipped:
            # a secret in a Latin-1/config file must not evade the scan.
            text = path.read_bytes().decode("utf-8", errors="ignore")
        except OSError:
            continue
        for kind, lineno in scan_text(text):
            problems.append(f"{path.relative_to(root)}:{lineno}: {kind}")
    return problems


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    args = parser.parse_args()
    problems = scan(Path(args.root).resolve())
    if problems:
        print("secret-like content found:", file=sys.stderr)
        print("\n".join(problems), file=sys.stderr)
        raise SystemExit(1)
    print("secret scan: clean")


if __name__ == "__main__":
    main()

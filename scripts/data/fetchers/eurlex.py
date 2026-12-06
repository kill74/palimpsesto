"""EUR-Lex fetcher (DA1) — currently blocked by an AWS WAF challenge.

The fetcher deliberately **does not** attempt to solve or bypass the bot
challenge. If a WAF challenge page is detected it raises `SourceBlockedError` with
an explicit message. Re-enable only with an authorised access path (Q17).
"""

from __future__ import annotations

from pathlib import Path

from scripts.data.client import PoliteClient
from scripts.data.fetchers.base import DocumentVersion

_BASE = "https://eur-lex.europa.eu/legal-content/PT/TXT/"


class SourceBlockedError(RuntimeError):
    """Raised when a source is protected by a bot challenge we will not bypass."""


def is_waf_challenge(body: str) -> bool:
    """Detect the AWS WAF challenge interstitial returned by EUR-Lex."""
    return "challenge.js" in body or "AwsWafIntegration" in body


class EurlexFetcher:
    """Fetcher for EUR-Lex CELEX documents (blocked until authorised)."""

    def __init__(self, client: PoliteClient) -> None:
        """Configure with a polite client.

        Args:
            client: The polite HTTP client to use.
        """
        self.client = client

    def list_candidates(self) -> list[dict[str, object]]:
        """Candidate CELEX ids; fetching is blocked, so return an empty list.

        Raises:
            SourceBlockedError: Always, with the reason (no silent empty result).
        """
        raise SourceBlockedError(
            "EUR-Lex serves an AWS WAF challenge; resolving it is out of scope. "
            "See docs/hardening/QUESTIONS.md Q17."
        )

    def fetch_versions(self, candidate: dict[str, object]) -> list[DocumentVersion]:
        """Refuse to fetch while the source is bot-protected.

        Args:
            candidate: CELEX candidate.

        Raises:
            SourceBlockedError: Always.
        """
        del candidate
        self.list_candidates()
        return []

    def normalize(self, version: DocumentVersion, output_dir: Path) -> Path:
        """Normalize a version (unreachable while blocked).

        Args:
            version: Version to normalize.
            output_dir: Output directory.

        Raises:
            SourceBlockedError: Always.
        """
        del version
        self.list_candidates()
        return output_dir / "unreachable.md"
